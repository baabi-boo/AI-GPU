// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"

#include <aigpu_dnn/activation.hpp>
#include <ATen/ops/empty.h>
#include <ATen/ops/gelu.h>
#include <ATen/ops/gelu_backward.h>
#include <ATen/ops/hardswish.h>
#include <ATen/ops/hardswish_backward.h>
#include <ATen/ops/leaky_relu.h>
#include <ATen/ops/leaky_relu_backward.h>
#include <ATen/ops/mish.h>
#include <ATen/ops/mish_backward.h>
#include <ATen/ops/relu.h>
#include <ATen/ops/silu.h>
#include <ATen/ops/silu_backward.h>
#include <torch/library.h>

namespace aigpu::framework {
namespace {

using dnn::Activation;
using dnn::Function;
using kernels::Status;

struct ActivationInput {
  Tensor input;
  Tensor upstream;
  Tensor output;
  DeviceIndex ordinal;

  ActivationInput(const Tensor& x, const Tensor& gradient)
      : input(host_view(x)), ordinal(x.device().index()) {
    if (gradient.defined()) {
      TORCH_CHECK(x.device() == gradient.device() && x.sizes() == gradient.sizes()
                      && x.scalar_type() == gradient.scalar_type(),
                  "aigpuDNN gradient must match activation shape, dtype and device");
      upstream = host_view(gradient);
    }
    output = fresh(x, x.sizes());
  }

  bool library_type() const {
    const auto dtype = input.scalar_type();
    return dtype == at::kFloat || dtype == at::kHalf || dtype == at::kBFloat16;
  }

  Tensor aten(const Tensor& value) {
    TORCH_CHECK(value.scalar_type() == output.scalar_type(), "unexpected activation dtype");
    host_view(output).copy_(value);
    record("aten.activation", ordinal);
    return output;
  }

  template <bool Gradient>
  Tensor evaluate(const Function& function, const char* name) {
    auto status = function.check();
    TORCH_CHECK(status == Status::ok, "aigpuDNN activation: ", kernels::describe(status));
    auto x = input.to(at::kFloat).contiguous();
    auto dy = Gradient ? upstream.to(at::kFloat).contiguous() : Tensor();
    auto result = host_view(output);
    auto tmp = result.scalar_type() == at::kFloat
        ? result : at::empty(x.sizes(), x.options());
    const auto* values = x.const_data_ptr<float>();
    const auto* gradients = Gradient ? dy.const_data_ptr<float>() : nullptr;
    auto* outputs = tmp.mutable_data_ptr<float>();
    for (int64_t i = 0; i < x.numel(); ++i) {
      dnn::Evaluation eval;
      auto code = function.evaluate<Gradient>(values[i], eval);
      TORCH_CHECK(code == Status::ok, "aigpuDNN ", name, " at element ", i,
                  ": ", kernels::describe(code));
      if constexpr (Gradient) {
        outputs[i] = eval.derivative * gradients[i];
      } else {
        outputs[i] = eval.value;
      }
    }
    if (!result.is_same(tmp)) {
      result.copy_(tmp);
    }
    record(std::string(Gradient ? "dnn.backward." : "dnn.forward.") + name, ordinal);
    return output;
  }
};

template <Activation Kind>
Tensor activate(const Tensor& x) {
  ActivationInput args(x, {});
  if constexpr (Kind == Activation::relu) {
    return args.library_type() ? args.evaluate<false>({Kind}, "relu") : args.aten(at::relu(args.input));
  } else if constexpr (Kind == Activation::silu) {
    return args.library_type() ? args.evaluate<false>({Kind}, "silu") : args.aten(at::silu(args.input));
  } else if constexpr (Kind == Activation::hard_swish) {
    return args.library_type() ? args.evaluate<false>({Kind}, "hardswish")
                               : args.aten(at::hardswish(args.input));
  } else {
    static_assert(Kind == Activation::mish);
    return args.library_type() ? args.evaluate<false>({Kind}, "mish") : args.aten(at::mish(args.input));
  }
}

template <Activation Kind>
Tensor pullback(const Tensor& gradient, const Tensor& x) {
  ActivationInput args(x, gradient);
  if constexpr (Kind == Activation::silu) {
    return args.library_type() ? args.evaluate<true>({Kind}, "silu")
                               : args.aten(at::silu_backward(args.upstream, args.input));
  } else if constexpr (Kind == Activation::hard_swish) {
    return args.library_type() ? args.evaluate<true>({Kind}, "hardswish")
                               : args.aten(at::hardswish_backward(args.upstream, args.input));
  } else {
    static_assert(Kind == Activation::mish);
    return args.library_type() ? args.evaluate<true>({Kind}, "mish")
                               : args.aten(at::mish_backward(args.upstream, args.input));
  }
}

Function approximation(c10::string_view mode) {
  TORCH_CHECK(mode == "none" || mode == "tanh", "unknown GELU approximation ", mode);
  return {mode == "none" ? Activation::gelu : Activation::gelu_tanh};
}

Tensor gaussian(const Tensor& x, c10::string_view mode) {
  ActivationInput args(x, {});
  return args.library_type() ? args.evaluate<false>(approximation(mode), "gelu")
                             : args.aten(at::gelu(args.input, mode));
}

Tensor gaussian_gradient(const Tensor& gradient, const Tensor& x, c10::string_view mode) {
  ActivationInput args(x, gradient);
  return args.library_type() ? args.evaluate<true>(approximation(mode), "gelu")
                             : args.aten(at::gelu_backward(args.upstream, args.input, mode));
}

Tensor leaky(const Tensor& x, const at::Scalar& slope) {
  ActivationInput args(x, {});
  if (!args.library_type() || slope.toDouble() < 0) {
    return args.aten(at::leaky_relu(args.input, slope));
  }
  return args.evaluate<false>(Function::leaky_relu(slope.toFloat()), "leaky_relu");
}

Tensor leaky_gradient(const Tensor& gradient, const Tensor& x, const at::Scalar& slope, bool result) {
  ActivationInput args(x, gradient);
  if (!args.library_type() || slope.toDouble() < 0 || result) {
    return args.aten(at::leaky_relu_backward(args.upstream, args.input, slope, result));
  }
  return args.evaluate<true>(Function::leaky_relu(slope.toFloat()), "leaky_relu");
}

} // namespace

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("relu", activate<Activation::relu>);
  module.impl("silu", activate<Activation::silu>);
  module.impl("silu_backward", pullback<Activation::silu>);
  module.impl("hardswish", activate<Activation::hard_swish>);
  module.impl("hardswish_backward", pullback<Activation::hard_swish>);
  module.impl("mish", activate<Activation::mish>);
  module.impl("mish_backward", pullback<Activation::mish>);
  module.impl("gelu", gaussian);
  module.impl("gelu_backward", gaussian_gradient);
  module.impl("leaky_relu", leaky);
  module.impl("leaky_relu_backward", leaky_gradient);
}

} // namespace aigpu::framework

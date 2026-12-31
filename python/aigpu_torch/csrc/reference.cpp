// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"
#include "write.hpp"

#include <ATen/MemoryOverlap.h>
#include <ATen/core/dispatch/Dispatcher.h>
#include <ATen/ops/empty.h>
#include <ATen/ops/empty_strided.h>
#include <c10/core/DeviceGuard.h>
#include <torch/library.h>

#include <algorithm>
#include <optional>
#include <utility>
#include <vector>

namespace aigpu::framework {
namespace {

using Value = c10::IValue;
using Stack = std::vector<Value>;
using Handle = c10::OperatorHandle;
using Argument = c10::Argument;

// CPU implementations run only for the explicitly bound value operators
// below. A schema returning an input view needs a real PrivateUse1 view
// kernel. Crossing that boundary with a host alias would lose ownership
// and autograd's storage/version relationships.
class HostCall {
public:
  HostCall(const Handle& op, Stack& stack) : op_(op), stack_(stack) {}

  void run() {
    const auto& schema = op_.schema();
    const auto& arguments = schema.arguments();
    TORCH_CHECK(stack_.size() >= arguments.size(), "incomplete argument stack for ", schema);
    const auto start = stack_.size() - arguments.size();
    for (size_t i = 0; i < arguments.size(); ++i) {
      inspect(stack_[start + i], arguments[i]);
    }
    TORCH_CHECK(ordinal_.has_value(), "no logical device specified for ", schema);
    const c10::DeviceGuard guard(Device(kType, *ordinal_));
    const auto& returns = schema.returns();
    for (const auto& result : returns) {
      const auto* alias = result.alias_info();
      TORCH_CHECK(!alias || alias->isWrite(), "aigpu view requires an alias kernel for ", schema);
    }
    Stack call;
    call.reserve(arguments.size());
    for (size_t i = 0; i < arguments.size(); ++i) {
      call.emplace_back(input(stack_[start + i], arguments[i]));
    }
    op_.redispatchBoxed(c10::DispatchKeySet(c10::DispatchKey::CPU), &call);
    TORCH_CHECK(call.size() == returns.size(), "inconsistent CPU result count for ", schema);
    for (size_t i = 0; i < call.size(); ++i) {
      if (returns[i].alias_info()) {
        TORCH_CHECK(call[i].isTensor() && write_.defined() && call[i].toTensor().is_same(write_),
                    "unexpected mutable return for ", schema);
        call[i] = original_;
      } else {
        call[i] = to_device(call[i]);
      }
    }
    commit_write();
    stack_.resize(start);
    for (auto& result : call) {
      stack_.push_back(std::move(result));
    }
    record(c10::toString(op_.operator_name()), *ordinal_);
  }

private:
  void select_device(Device target) {
    auto id = resolve(target).index();
    TORCH_CHECK(!ordinal_ || *ordinal_ == id,
                "expected all tensors on one logical aigpu device for ", op_.schema());
    ordinal_ = id;
  }

  void inspect_tensor(const Tensor& value, const Argument& arg) {
    if (!value.defined()) {
      return;
    }
    const bool write = arg.alias_info() && arg.alias_info()->isWrite();
    if (value.device().is_cpu()) {
      const bool indices = arg.name() == "indices" && arg.type()->kind() == c10::TypeKind::ListType;
      TORCH_CHECK(!write && (value.dim() == 0 || indices),
                  "CPU tensor ", arg.name(), " is incompatible with ", op_.schema());
      return;
    }
    select_device(value.device());
    validate_storage(value);
    if (write) {
      TORCH_CHECK(!original_.defined(), "aigpu host bridge supports one destination");
      check_distinct_elements(value);
      original_ = value;
      resize_ = arg.name() == "out";
    }
  }

  void inspect(const Value& value, const Argument& arg) {
    if (value.isTensor()) {
      inspect_tensor(value.toTensor(), arg);
    } else if (value.isTensorList()) {
      for (const auto& tensor : value.toTensorVector()) {
        inspect_tensor(tensor, arg);
      }
    } else if (value.isOptionalTensorList()) {
      auto list = value.toOptionalTensorList();
      for (size_t i = 0; i < list.size(); ++i) {
        auto item = list.get(i);
        if (item) {
          inspect_tensor(*item, arg);
        }
      }
    } else if (value.isDevice()) {
      select_device(value.toDevice());
    }
  }

  Tensor read(const Tensor& value) const {
    if (!value.defined() || value.device().is_cpu()) {
      return value;
    }
    if (original_.defined() && !original_.is_same(value)) {
      at::assert_no_partial_overlap(original_, value);
    }
    return host_view(value);
  }

  Value input(const Value& value, const Argument& arg) {
    if (value.isTensor()) {
      auto host = read(value.toTensor());
      if (arg.alias_info() && arg.alias_info()->isWrite()) {
        // Commit mutations only after a successful kernel. A failing
        // index or shape validation cannot leave half an update visible.
        write_ = host.clone(at::MemoryFormat::Preserve);
        return write_;
      }
      return host;
    }
    if (value.isTensorList()) {
      auto tensors = value.toTensorList();
      c10::List<Tensor> values;
      values.reserve(tensors.size());
      for (size_t i = 0; i < tensors.size(); ++i) {
        values.push_back(read(tensors.get(i)));
      }
      return values;
    }
    if (value.isOptionalTensorList()) {
      auto tensors = value.toOptionalTensorList();
      c10::List<std::optional<Tensor>> values;
      values.reserve(tensors.size());
      for (size_t i = 0; i < tensors.size(); ++i) {
        auto item = tensors.get(i);
        if (item) {
          item = read(*item);
        }
        values.push_back(std::move(item));
      }
      return values;
    }
    if (value.isDevice()) {
      return Device(c10::DeviceType::CPU);
    }
    return value;
  }

  Tensor copy_result(const Tensor& value) const {
    if (!value.defined()) {
      return {};
    }
    TORCH_CHECK(value.device().is_cpu() && value.layout() == at::kStrided,
                "expected strided host result for ", op_.schema());
    const auto options = value.options().device(Device(kType, *ordinal_));
    auto output = value.is_non_overlapping_and_dense()
        ? at::empty_strided(value.sizes(), value.strides(), options)
        : at::empty(value.sizes(), options);
    host_view(output).copy_(value);
    return output;
  }

  Value to_device(const Value& value) const {
    if (value.isTensor()) {
      return copy_result(value.toTensor());
    }
    if (value.isTensorList()) {
      c10::List<Tensor> tensors;
      for (const auto& item : value.toTensorVector()) {
        tensors.push_back(copy_result(item));
      }
      return tensors;
    }
    TORCH_CHECK(value.isBool() || value.isInt() || value.isDouble() || value.isNone(),
                "aigpu cannot transport return type ", value.tagKind());
    return value;
  }

  void commit_write() {
    if (!original_.defined()) {
      return;
    }
    TORCH_CHECK(write_.defined() && original_.scalar_type() == write_.scalar_type(),
                "aigpu host operation changed output dtype");
    if (original_.sizes() != write_.sizes()) {
      TORCH_CHECK(resize_, "an in-place kernel cannot resize the input");
      original_.resize_(write_.sizes());
    }
    host_view(original_).copy_(write_);
  }

  const Handle& op_;
  Stack& stack_;
  std::optional<DeviceIndex> ordinal_;
  Tensor original_;
  Tensor write_;
  bool resize_ = false;
};

void dispatch(const Handle& op, Stack* stack) {
  HostCall(op, *stack).run();
}

// Value operations are individually registered. Excluding random
// operations keeps the default CPU RNG isolated from device RNG state.
constexpr const char* operators[] = {
    "add.Tensor", "add.Scalar", "add_.Tensor", "add_.Scalar", "sub.Tensor", "sub.Scalar",
    "sub_.Tensor", "sub_.Scalar", "rsub.Tensor", "rsub.Scalar", "mul.Tensor", "mul.Scalar",
    "mul_.Tensor", "mul_.Scalar", "mul.out", "mul.Scalar_out",
    "div.Tensor", "div.Scalar", "div_.Tensor", "div_.Scalar",
    "div.Tensor_mode", "div.Scalar_mode", "div_.Tensor_mode", "div_.Scalar_mode",
    "addcmul", "addcmul_", "addcdiv", "addcdiv_", "lerp.Scalar", "lerp.Tensor",
    "lerp_.Scalar", "lerp_.Tensor", "pow.Tensor_Scalar", "pow.Tensor_Tensor", "pow.Scalar",
    "pow_.Scalar", "pow_.Tensor", "floor_divide", "floor_divide.Scalar", "remainder.Tensor",
    "remainder.Scalar", "remainder.Scalar_Tensor", "fmod.Tensor", "fmod.Scalar",
    "reciprocal", "reciprocal_", "neg", "neg_", "abs", "abs_", "sign", "sign_", "ceil", "ceil_",
    "trunc", "trunc_", "floor", "floor_", "round", "round_", "round.decimals", "frac", "frac_",
    "sgn", "sgn_", "sgn.out", "sqrt", "sqrt_", "rsqrt", "rsqrt_",
    "clamp", "clamp_", "clamp.Tensor", "clamp_.Tensor",
    "clamp_min", "clamp_min_", "clamp_max", "clamp_max_", "maximum", "minimum", "fmin", "fmax",
    "nan_to_num", "nan_to_num_", "exp", "exp_", "expm1", "expm1_", "exp2", "exp2_",
    "log", "log_", "log1p", "log1p_", "log2", "log2_", "log10", "log10_", "sin", "sin_",
    "cos", "cos_", "tan", "tan_", "tanh", "tanh_", "asin", "acos", "atan", "atan2", "sinh",
    "cosh", "asinh", "acosh", "atanh", "erf", "erf_", "erfc", "erfinv", "erfinv_",
    "sigmoid", "sigmoid_", "sigmoid_backward", "tanh_backward", "threshold", "threshold_",
    "threshold_backward", "relu_", "silu_", "gelu_", "leaky_relu_", "softplus", "softplus_backward",
    "logical_not", "logical_and", "logical_or", "logical_xor", "bitwise_not", "bitwise_and.Tensor",
    "bitwise_and.Scalar", "bitwise_or.Tensor", "bitwise_or.Scalar", "bitwise_xor.Tensor",
    "bitwise_xor.Scalar", "eq.Tensor", "eq.Scalar", "ne.Tensor", "ne.Scalar", "lt.Tensor",
    "lt.Scalar", "le.Tensor", "le.Scalar", "gt.Tensor", "gt.Scalar", "ge.Tensor", "ge.Scalar",
    "equal", "isnan", "isinf", "where.self",
    "sum", "sum.dim_IntList", "mean", "mean.dim", "prod", "prod.dim_int", "max", "max.dim",
    "min", "min.dim", "amin", "amax", "aminmax", "argmax", "argmin", "any", "all", "any.dim",
    "all.dim", "any.dims", "all.dims", "count_nonzero", "count_nonzero.dim_IntList",
    "std.correction", "var.correction", "var_mean.correction", "std_mean.correction",
    "cumsum", "cumprod", "cummax", "cummin", "logcumsumexp", "logsumexp", "linalg_vector_norm",
    "norm.Scalar", "norm.ScalarOpt_dim", "topk", "sort", "sort.stable", "kthvalue", "median",
    "median.dim", "mode", "cat", "stack", "repeat", "flip", "roll", "tril", "triu", "nonzero",
    "take", "gather", "index_select", "index.Tensor", "index_add", "index_add_", "index_copy",
    "index_copy_", "_index_put_impl_", "masked_select", "masked_fill.Scalar", "masked_fill.Tensor",
    "masked_fill_.Scalar", "masked_fill_.Tensor", "masked_scatter", "masked_scatter_",
    "scatter.src", "scatter.value", "scatter_.src", "scatter_.value", "scatter_add", "scatter_add_",
    "scatter_reduce.two", "scatter_reduce_.two",
    "_safe_softmax", "_softmax", "_softmax_backward_data", "_log_softmax", "_log_softmax_backward_data",
    "native_layer_norm", "native_layer_norm_backward", "native_group_norm", "native_group_norm_backward",
    "nll_loss_forward", "nll_loss_backward", "nll_loss2d_forward", "nll_loss2d_backward",
    "mse_loss", "mse_loss_backward", "smooth_l1_loss", "smooth_l1_loss_backward",
    "binary_cross_entropy", "binary_cross_entropy_backward", "log_sigmoid_forward",
    "log_sigmoid_backward", "embedding", "embedding_dense_backward", "embedding_renorm_",
    "arange", "arange.start", "arange.start_step", "arange.start_out", "arange.out",
    "linspace", "linspace.out", "eye", "eye.m", "eye.out", "eye.m_out"};

std::vector<std::string> reference_ops() {
  return {std::begin(operators), std::end(operators)};
}

} // namespace

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  for (auto name : operators) {
    module.impl(name, torch::CppFunction::makeFromBoxedFunction<&dispatch>());
  }
}

TORCH_LIBRARY_FRAGMENT(aigpu_runtime, module) {
  module.def("reference_ops() -> str[]", reference_ops);
}

} // namespace aigpu::framework

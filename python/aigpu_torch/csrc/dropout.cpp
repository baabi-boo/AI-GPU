// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"

#include <ATen/ops/mul.h>
#include <torch/library.h>

#include <cmath>
#include <tuple>

namespace aigpu::framework {
namespace {

Tensor masked(const Tensor& input, const Tensor& mask, double scale) {
  TORCH_CHECK(input.device() == mask.device() && input.sizes() == mask.sizes(),
              "dropout mask must match input shape and device");
  TORCH_CHECK(mask.scalar_type() == at::kBool, "expected a boolean dropout mask");
  auto result = fresh(input, input.sizes());
  auto output = host_view(result);
  at::mul_out(output, host_view(input), host_view(mask));
  output.mul_(scale);
  return result;
}

std::tuple<Tensor, Tensor> dropout(const Tensor& input, double p, std::optional<bool> training) {
  TORCH_CHECK(p >= 0 && p <= 1, "dropout probability must lie in [0,1]");
  TORCH_CHECK(input.is_floating_point(), "dropout requires floating-point input");
  validate_storage(input);
  auto mask = fresh(input, input.sizes(), at::kBool);
  const double retain = training.value_or(true) ? 1 - p : 1;
  if (retain > 0 && retain < 1) {
    // Sampling through the logical device preserves per-ordinal RNG
    // snapshots, including when multiple streams use the same device.
    mask.bernoulli_(retain);
  } else {
    mask.fill_(retain != 0);
  }
  auto output = masked(input, mask, retain > 0 ? 1 / retain : 0);
  record("dnn.forward.dropout", input.device().index());
  return {std::move(output), std::move(mask)};
}

Tensor dropout_gradient(const Tensor& gradient, const Tensor& mask, double scale) {
  TORCH_CHECK(gradient.is_floating_point() && std::isfinite(scale),
              "expected a floating-point gradient and finite dropout scale");
  auto result = masked(gradient, mask, scale);
  record("dnn.backward.dropout", gradient.device().index());
  return result;
}

} // namespace

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("native_dropout", dropout);
  module.impl("native_dropout_backward", dropout_gradient);
}

} // namespace aigpu::framework

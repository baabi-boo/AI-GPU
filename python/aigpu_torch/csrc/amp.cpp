// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"
#include "write.hpp"

#include <ATen/MemoryOverlap.h>
#include <ATen/autocast_mode.h>
#include <ATen/ops/_amp_foreach_non_finite_check_and_unscale.h>
#include <ATen/ops/_amp_update_scale.h>
#include <torch/library.h>

#include <cmath>
#include <limits>
#include <unordered_map>
#include <vector>

namespace aigpu::framework {
namespace {

void scalar_control(const Tensor& value, Device device, at::ScalarType type, const char* name) {
  TORCH_CHECK(value.device() == device && value.scalar_type() == type && value.numel() == 1,
              "expected a single ", type, " on ", device, " for ", name);
  validate_storage(value);
}

void disjoint(const Tensor& a, const Tensor& b) {
  TORCH_CHECK(!a.storage().is_alias_of(b.storage())
                  || at::get_overlap_status(a, b) == at::MemOverlapStatus::No,
              "AMP controls and gradient regions must be disjoint");
}

void unscale(at::TensorList gradients, Tensor& found_inf, const Tensor& inverse) {
  const auto target = resolve(found_inf.device());
  scalar_control(found_inf, target, at::kFloat, "found_inf");
  scalar_control(inverse, target, at::kFloat, "inv_scale");
  disjoint(inverse, found_inf);
  auto flag = host_view(found_inf);
  auto factor = host_view(inverse);
  std::vector<Tensor> work;
  work.reserve(gradients.size());
  std::unordered_map<const c10::StorageImpl*, std::vector<Tensor>> prior;
  // Validate the whole bucket before applying the first scale. Multiple
  // nonoverlapping parameter gradients may share a flat gradient buffer.
  for (const auto& grad : gradients) {
    TORCH_CHECK(grad.device() == target && grad.layout() == at::kStrided,
                "expected dense gradients on ", target);
    TORCH_CHECK(grad.scalar_type() == at::kFloat || grad.scalar_type() == at::kDouble
                    || grad.scalar_type() == at::kHalf || grad.scalar_type() == at::kBFloat16,
                "unsupported AMP gradient type ", grad.scalar_type());
    check_distinct_elements(grad);
    disjoint(grad, inverse);
    disjoint(grad, found_inf);
    auto& previous = prior[grad.storage().unsafeGetStorageImpl()];
    for (const auto& item : previous) {
      disjoint(grad, item);
    }
    previous.push_back(grad);
    work.push_back(host_view(grad));
  }
  at::_amp_foreach_non_finite_check_and_unscale_(work, flag, factor);
  record("amp.unscale", target.index(), static_cast<int64_t>(work.size()));
  if (flag.item<float>() != 0) {
    record("amp.nonfinite", target.index());
  }
}

Tensor& adjust_scale(Tensor& scale, Tensor& growth, const Tensor& found_inf, double increase,
                     double backoff, int64_t interval) {
  const auto target = resolve(scale.device());
  scalar_control(scale, target, at::kFloat, "scale");
  scalar_control(growth, target, at::kInt, "growth_tracker");
  scalar_control(found_inf, target, at::kFloat, "found_inf");
  disjoint(scale, growth);
  disjoint(scale, found_inf);
  disjoint(growth, found_inf);
  TORCH_CHECK(std::isfinite(increase) && increase > 1 && backoff > 0 && backoff < 1,
              "expected finite AMP growth above one and backoff strictly between zero and one");
  TORCH_CHECK(interval > 0 && interval <= std::numeric_limits<int32_t>::max(),
              "invalid AMP growth interval");
  auto value = host_view(scale);
  auto counter = host_view(growth);
  auto flag = host_view(found_inf);
  const int32_t steps = counter.item<int32_t>();
  TORCH_CHECK(steps >= 0 && steps < interval, "AMP growth tracker outside interval");
  at::_amp_update_scale_(value, counter, flag, increase, backoff, interval);
  record("amp.update", target.index());
  return scale;
}

} // namespace

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("_amp_foreach_non_finite_check_and_unscale_", unscale);
  module.impl("_amp_update_scale_", adjust_scale);
}

// Autocasting is a dispatch layer. Kernels without a casting policy
// keep their input dtype and still need a device implementation.
TORCH_LIBRARY_IMPL(_, AutocastPrivateUse1, module) {
  module.fallback(torch::CppFunction::makeFallthrough());
}

TORCH_LIBRARY_IMPL(aten, AutocastPrivateUse1, m) {
  KERNEL_PRIVATEUSEONE(mm, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(bmm, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(matmul, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(linear, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(mv, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(addmv, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(addmm, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(baddbmm, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(scaled_dot_product_attention, lower_precision_fp)
  KERNEL_PRIVATEUSEONE(layer_norm, fp32)
  KERNEL_PRIVATEUSEONE(group_norm, fp32)
  KERNEL_PRIVATEUSEONE(native_layer_norm, fp32)
  KERNEL_PRIVATEUSEONE(mse_loss, fp32)
  KERNEL_PRIVATEUSEONE(smooth_l1_loss, fp32)
  KERNEL_PRIVATEUSEONE(cross_entropy_loss, fp32)
  KERNEL_PRIVATEUSEONE(nll_loss, fp32)
  KERNEL_PRIVATEUSEONE(nll_loss2d, fp32)
  KERNEL_PRIVATEUSEONE(binary_cross_entropy_with_logits, fp32)
  KERNEL_PRIVATEUSEONE(exp, fp32)
  KERNEL_PRIVATEUSEONE(expm1, fp32)
  KERNEL_PRIVATEUSEONE(log, fp32)
  KERNEL_PRIVATEUSEONE(log1p, fp32)
  KERNEL_PRIVATEUSEONE(log2, fp32)
  KERNEL_PRIVATEUSEONE(log10, fp32)
  KERNEL_PRIVATEUSEONE(reciprocal, fp32)
  KERNEL_PRIVATEUSEONE(rsqrt, fp32)
  KERNEL_PRIVATEUSEONE(softplus, fp32)
  KERNEL_PRIVATEUSEONE(pow, Tensor_Scalar, fp32)
  KERNEL_PRIVATEUSEONE(pow, Tensor_Tensor, fp32)
  KERNEL_PRIVATEUSEONE(pow, Scalar, fp32)
  KERNEL_PRIVATEUSEONE(softmax, int, fp32_set_opt_dtype)
  KERNEL_PRIVATEUSEONE(log_softmax, int, fp32_set_opt_dtype)
  KERNEL_PRIVATEUSEONE(sum, fp32_set_opt_dtype)
  KERNEL_PRIVATEUSEONE(sum, dim_IntList, fp32_set_opt_dtype)
  KERNEL_PRIVATEUSEONE(prod, fp32_set_opt_dtype)
  KERNEL_PRIVATEUSEONE(cumsum, fp32_set_opt_dtype)
}

} // namespace aigpu::framework

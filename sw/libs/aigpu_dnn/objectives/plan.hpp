// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "mass_gradient.hpp"
#include "../../aigpu_blas/ports/layout.hpp"

namespace aigpu::dnn::objectives::native {

namespace ports = blas::ports;
using ports::Role;

static_assert(sizeof(aigpu_ce_shape) == 40 && sizeof(aigpu_ce_sizes) == 56);
static_assert(sizeof(aigpu_ce_arrays) == 14 * sizeof(void*) && sizeof(aigpu_ce_summary) == 64);
static_assert(offsetof(aigpu_ce_arrays, loss) == 9 * sizeof(void*));
static_assert(static_cast<uint32_t>(Reduction::label_mean) == AIGPU_CE_LABEL_MEAN);

enum Slot : size_t {
  logits,
  mass,
  sample_weights,
  class_weights,
  column_bias,
  score_bias,
  temperatures,
  upstream,
  loss,
  probabilities,
  d_logits,
  d_mass,
  slot_count
};

using Layout = ports::Layout<slot_count>;

class Plan {
public:
  static Status build(const aigpu_ce_shape& shape, Plan& result) {
    Plan plan;
    plan.shape_ = shape;
    Status status = plan.check_settings();
    if (status == Status::ok) {
      status = plan.reserve();
    }
    if (status == Status::ok) {
      status = plan.record_sizes();
    }
    if (status == Status::ok) {
      result = plan;
    }
    return status;
  }

  aigpu_ce_shape shape() const {
    return shape_;
  }

  aigpu_ce_sizes sizes() const {
    return sizes_;
  }

  const Layout& layout() const & {
    return layout_;
  }

  const Layout& layout() const && = delete;

  bool selected(uint32_t flag) const {
    return (shape_.flags & flag) != 0;
  }

  bool rows() const {
    return shape_.reduction == AIGPU_CE_ROWS;
  }

  Reduction reduction() const {
    return static_cast<Reduction>(shape_.reduction);
  }

  /// Check the side record extents before constructing alias regions.
  Status side(const aigpu_ce_arrays& arrays, Region& labels, Region& summary) const {
    if (!sizes_.device_bytes) {
      return Status::wrong_order;
    }
    if (selected(AIGPU_CE_DENSE) == bool(arrays.labels)) {
      return Status::invalid_argument;
    }
    Span<const uint32_t> classes{arrays.labels, arrays.labels ? shape_.rows : 0};
    Span<aigpu_ce_summary> stats{arrays.summary, arrays.summary ? 1u : 0u};
    Status status = classes.check(classes.size);
    if (status == Status::ok) {
      status = stats.check(stats.size);
    }
    if (status != Status::ok) {
      return status;
    }
    labels = classes.region(classes.size);
    summary = stats.region(stats.size);
    return Status::ok;
  }

private:
  aigpu_ce_shape shape_{};
  aigpu_ce_sizes sizes_{};
  Layout layout_;

  Status check_settings() const {
    if (!shape_.rows || !shape_.classes) {
      return Status::invalid_shape;
    }
    if (!valid(reduction()) || shape_.flags >= (AIGPU_CE_D_MASS << 1)) {
      return Status::unsupported;
    }
    if (shape_.reserved) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(shape_.scale) || !kernels::finite(shape_.cap)
        || !kernels::finite(shape_.smoothing) || !kernels::finite(shape_.z_loss)) {
      return Status::nonfinite;
    }
    if (shape_.scale <= 0 || shape_.cap < 0 || shape_.smoothing < 0
        || shape_.smoothing > 1 || shape_.z_loss < 0) {
      return Status::invalid_argument;
    }
    if (selected(AIGPU_CE_DENSE)) {
      if (shape_.ignore != UINT32_MAX || reduction() == Reduction::label_mean) {
        return Status::invalid_argument;
      }
    } else if (selected(AIGPU_CE_D_MASS)) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  Status reserve() {
    auto m = shape_.rows;
    auto n = shape_.classes;
    auto values = rows() ? m : 1u;
    Status status = layout_.add(logits, Role::input, m, n);
    auto add = [&](Slot slot, Role role, size_t r, size_t c, bool enabled = true) {
      if (enabled && status == Status::ok) {
        status = layout_.add(slot, role, r, c);
      }
    };
    add(mass, Role::input, m, n, selected(AIGPU_CE_DENSE));
    add(sample_weights, Role::input, m, 1, selected(AIGPU_CE_SAMPLE_WEIGHTS));
    add(class_weights, Role::input, 1, n, selected(AIGPU_CE_CLASS_WEIGHTS));
    add(column_bias, Role::input, 1, n, selected(AIGPU_CE_COLUMN_BIAS));
    add(score_bias, Role::input, m, n, selected(AIGPU_CE_SCORE_BIAS));
    add(temperatures, Role::input, m, 1, selected(AIGPU_CE_TEMPERATURES));
    add(upstream, Role::input, values, 1, selected(AIGPU_CE_D_LOGITS | AIGPU_CE_D_MASS));
    add(loss, Role::output, values, 1);
    add(probabilities, Role::output, m, n, selected(AIGPU_CE_PROBABILITIES));
    add(d_logits, Role::output, m, n, selected(AIGPU_CE_D_LOGITS));
    add(d_mass, Role::output, m, n, selected(AIGPU_CE_D_MASS));
    return status == Status::ok ? layout_.seal() : status;
  }

  Status record_sizes() {
    size_t labels = 0;
    size_t records;
    size_t total;
    if ((!selected(AIGPU_CE_DENSE) && !kernels::checked_mul(shape_.rows, sizeof(uint32_t), labels))
        || !kernels::checked_mul(shape_.rows, sizeof(LossRecord), records)
        || !kernels::checked_add(records, sizeof(Statistics), records)
        || !kernels::checked_add(layout_.bytes(), labels, total)
        || !kernels::checked_add(total, records, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes_ = {layout_.elements(logits), layout_.elements(loss), layout_.elements(upstream),
              layout_.bytes(), labels, records, total};
    return Status::ok;
  }
};

} // namespace aigpu::dnn::objectives::native

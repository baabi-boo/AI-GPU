// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../planes.hpp"

namespace aigpu::quant::delayed {

using Configuration = aigpu_q_shape;
using State = aigpu_q_state;
using Summary = aigpu_q_summary;

inline constexpr size_t observation_limit = 4096;
inline constexpr float smallest = 0x1p-149f;
inline constexpr float largest = 0x1.fffffep127f;

inline Status describe(uint32_t format, Specification& output) {
  Specification spec;
  switch (format) {
  case AIGPU_Q_E4M3FN:
    spec.format = Format::e4m3fn;
    break;
  case AIGPU_Q_E5M2:
    spec.format = Format::e5m2;
    break;
  case AIGPU_Q_MXE4M3FN:
    spec = {Format::e4m3fn, Scaling::mx};
    break;
  case AIGPU_Q_MXE5M2:
    spec = {Format::e5m2, Scaling::mx};
    break;
  case AIGPU_Q_MXE3M2:
    spec = {Format::e3m2, Scaling::mx};
    break;
  case AIGPU_Q_MXE2M3:
    spec = {Format::e2m3, Scaling::mx};
    break;
  case AIGPU_Q_MXFP4:
    spec = {Format::e2m1, Scaling::mx};
    break;
  case AIGPU_Q_NVFP4:
    spec = {Format::e2m1, Scaling::nvfp4};
    break;
  case AIGPU_Q_INT8:
    spec.format = Format::i8;
    break;
  case AIGPU_Q_INT4:
    spec.format = Format::i4;
    break;
  case AIGPU_Q_FP16:
    spec.format = Format::f16;
    break;
  case AIGPU_Q_BF16:
    spec.format = Format::bf16;
    break;
  default:
    return Status::unsupported;
  }
  output = spec;
  return Status::ok;
}

/// A dequantization multiplier, including the largest possible block
/// multiplier for NVFP4. For MX the per-block exponent is adjusted
/// individually to keep storage and reconstruction in range.
inline double range(Specification spec, bool include_negative) {
  auto code = encoding(spec.format);
  if (include_negative && code.integer()) {
    return code.sign();
  }
  double unit = spec.scaling == Scaling::nvfp4 ? encoding(Format::e4m3fn).max_value : 1;
  return unit * code.max_value;
}

inline float power(int exponent) {
  if (exponent < -149 || exponent > 127) {
    return 0;
  }
  return exponent < -126 ? from_bits(1u << (exponent + 149))
                         : from_bits(static_cast<uint32_t>(exponent + 127) << 23);
}

inline bool binary(float value) {
  if (!kernels::finite(value) || value <= 0) {
    return false;
  }
  return value == power(detail::binary_exponent(value));
}

struct Bounds {
  float minimum = 0;
  float maximum = 0;

  bool contains(float value) const {
    return value >= minimum && value <= maximum;
  }
};

inline Bounds safe_bounds(Specification spec) {
  if (spec.check() != Status::ok) {
    return {};
  }
  // The smallest positive E4M3FN scale is 2^-9. Its product with
  // the outer multiplier must still be a positive FP32 number.
  float lower = spec.scaling == Scaling::nvfp4 ? 0x1p-140f : smallest;
  auto code = encoding(spec.format);
  double limit = code.integer() ? static_cast<double>(code.sign()) : code.max_value;
  double unit = spec.scaling == Scaling::nvfp4 ? encoding(Format::e4m3fn).max_value : 1;
  float upper = static_cast<float>(static_cast<double>(largest) / range(spec, true));
  // The reader rounds the block multiplier before multiplying by a
  // decoded lane. Apply that same rounding to the upper-bound test.
  while (static_cast<float>(unit * upper) * limit > largest) {
    upper = from_bits(bits_of(upper) - 1);
  }
  return {lower, upper};
}

inline Status geometry(const Configuration& config) {
  if (!config.rows || !config.cols || !config.history || !config.interval
      || config.history > observation_limit || config.peers > observation_limit) {
    return Status::invalid_shape;
  }
  size_t cells;
  if (!kernels::checked_mul(config.rows, config.cols, cells) || cells > PTRDIFF_MAX / sizeof(float)) {
    return Status::overflow;
  }
  constexpr uint32_t supported = AIGPU_Q_COLUMNS | AIGPU_Q_RESTORE
                               | AIGPU_Q_RESTORE_COLUMNS | AIGPU_Q_POWER_OF_TWO;
  if (config.reserved || (config.flags & ~supported) || config.mode > AIGPU_Q_FIXED) {
    return Status::unsupported;
  }
  if (((config.flags & AIGPU_Q_RESTORE_COLUMNS) && !(config.flags & AIGPU_Q_COLUMNS))
      || ((config.mode == AIGPU_Q_FIXED || config.mode == AIGPU_Q_CURRENT) && config.interval != 1)
      || config.margin > 31 || (config.mode == AIGPU_Q_FIXED && config.margin)) {
    return Status::invalid_argument;
  }
  if (!kernels::finite(config.minimum) || !kernels::finite(config.maximum)) {
    return Status::nonfinite;
  }
  if (config.minimum < 0 || config.maximum < 0) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

class Recipe {
public:
  static Status build(const Configuration& config, Recipe& output) {
    Status status = geometry(config);
    Recipe recipe;
    if (status == Status::ok) {
      status = describe(config.format, recipe.spec_);
    }
    if (status != Status::ok) {
      return status;
    }
    recipe.config_ = config;
    recipe.bounds_ = safe_bounds(recipe.spec_);
    auto& limits = recipe.bounds_;
    if (config.minimum) {
      limits.minimum = kernels::maximum(config.minimum, limits.minimum);
    }
    if (config.maximum) {
      limits.maximum = kernels::minimum(config.maximum, limits.maximum);
    }
    if (limits.maximum < limits.minimum) {
      return Status::invalid_argument;
    }
    if (recipe.powers()) {
      int first = detail::binary_exponent(limits.minimum);
      int last = detail::binary_exponent(limits.maximum);
      first += power(first) < limits.minimum;
      if (first > last) {
        return Status::invalid_argument;
      }
      limits = {power(first), power(last)};
    }
    output = recipe;
    return Status::ok;
  }

  Configuration config() const {
    return config_;
  }

  Bounds bounds() const {
    return bounds_;
  }

  bool powers() const {
    return (config_.flags & AIGPU_Q_POWER_OF_TWO) != 0;
  }

  bool columns() const {
    return (config_.flags & AIGPU_Q_COLUMNS) != 0;
  }

  bool restore(Layout order) const {
    return config_.flags & (order == Layout::row_major ? AIGPU_Q_RESTORE : AIGPU_Q_RESTORE_COLUMNS);
  }

  bool permits(float value) const {
    return bounds_.minimum > 0 && bounds_.contains(value) && (!powers() || binary(value));
  }

  Specification spec(float scale = 1) const {
    return {spec_.format, spec_.scaling, scale};
  }

  Shape shape(Layout order, float scale = 1) const {
    return {config_.rows, config_.cols, order, spec(scale)};
  }

  /// Round the required multiplier up within the safe interval. The
  /// selected maximum may cap a request for additional headroom.
  Status select(float peak, float previous, float& result) const {
    if (!bounds_.minimum) {
      return Status::wrong_order;
    }
    if (!kernels::finite(peak) || !kernels::finite(previous)) {
      return Status::nonfinite;
    }
    if (peak < 0 || (previous && !permits(previous))) {
      return Status::invalid_argument;
    }
    if (!peak && previous) {
      result = previous;
      return Status::ok;
    }
    double wanted = peak ? static_cast<double>(peak) * power(config_.margin) / range(spec_, false) : 1.0;
    if (wanted <= bounds_.minimum) {
      result = bounds_.minimum;
    } else if (wanted >= bounds_.maximum) {
      result = bounds_.maximum;
    } else {
      float candidate = static_cast<float>(wanted);
      if (powers()) {
        int exponent = detail::binary_exponent(candidate);
        result = power(exponent + (power(exponent) < wanted));
      } else {
        result = from_bits(bits_of(candidate) + static_cast<uint32_t>(candidate < wanted));
      }
    }
    return permits(result) ? Status::ok : Status::overflow;
  }

private:
  Configuration config_{};
  Specification spec_;
  Bounds bounds_;
};

static_assert(sizeof(Configuration) == 48 && sizeof(State) == 16);
static_assert(sizeof(aigpu_q_metrics) == 40 && sizeof(Summary) == 96);

} // namespace aigpu::quant::delayed

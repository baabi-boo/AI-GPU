// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "recipe.hpp"
#include "../quantize.hpp"

namespace aigpu::quant::delayed {

namespace cast_detail {

/// Input and scale are FP32. Compute the quotient in FP64 to avoid
/// rounding to an FP32 tie before rounding to the target format.
inline uint32_t integer(double value, Encoding code) {
  bool negative = value < 0;
  double magnitude = __builtin_fabs(value);
  uint32_t limit = negative ? code.sign() : code.largest;
  uint32_t rounded = limit;
  if (magnitude < limit) {
    rounded = static_cast<uint32_t>(magnitude);
    double fraction = magnitude - rounded;
    rounded += fraction > .5 || (fraction == .5 && (rounded & 1));
  }
  return (negative ? 0u - rounded : rounded) & (code.sign() * 2 - 1);
}

/// Positive payload codes are monotone. A preliminary FP32 rounding
/// can shift the nearest code only at an adjacent midpoint. Compare
/// to the original quotient to repair that case, including subnormals.
inline uint32_t positive(double value, Encoding code) {
  if (value >= code.max_value) {
    return code.largest;
  }
  uint32_t candidate = detail::encode_finite(static_cast<float>(value), code);
  double rounded = detail::decode_finite(candidate, code);
  if (value < rounded && candidate) {
    double below = detail::decode_finite(candidate - 1, code);
    double middle = .5 * (rounded + below);
    if (value < middle || (value == middle && (candidate & 1))) {
      return candidate - 1;
    }
  }
  if (value > rounded && candidate < code.largest) {
    double above = detail::decode_finite(candidate + 1, code);
    double middle = .5 * (rounded + above);
    if (value > middle || (value == middle && (candidate & 1))) {
      return candidate + 1;
    }
  }
  return candidate;
}

/// All nonzero ratios of finite FP32 magnitudes, including the
/// subnormal endpoints, are normal in binary64.
inline int exponent(double ratio) {
  static_assert(__DBL_MANT_DIG__ == 53 && __DBL_MAX_EXP__ == 1024 && sizeof(double) == sizeof(uint64_t));
  uint64_t bits;
  __builtin_memcpy(&bits, &ratio, sizeof(bits));
  return static_cast<int>((bits >> 52) & 0x7ffu) - 1023;
}

} // namespace cast_detail

struct BlockScale {
  uint8_t raw = 0;
  float value = 0;
  bool saturated = false;
};

struct Lane {
  uint32_t code = 0;
  float restored = 0;
};

/// Low-precision payloads and positive block factors use nearest,
/// ties-to-even encoding. Intersect the usable MX exponent interval
/// with the FP32 limits imposed by the selected tensor multiplier.
class Codec {
public:
  static Status open(Specification spec, Codec& output) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    auto code = encoding(spec.format);
    if (code.padding || code.bits > 16) {
      return Status::unsupported;
    }
    if (!safe_bounds(spec).contains(spec.tensor_scale)) {
      return Status::invalid_argument;
    }
    Codec codec;
    codec.spec_ = spec;
    codec.code_ = code;
    if (spec.scaling == Scaling::mx) {
      codec.low_ = kernels::maximum(-127, -149 - detail::binary_exponent(spec.tensor_scale));
      double denominator = static_cast<double>(spec.tensor_scale) * code.max_value;
      codec.high_ = kernels::minimum(127, cast_detail::exponent(largest / denominator));
      if (codec.low_ > codec.high_) {
        return Status::overflow;
      }
    }
    output = codec;
    return Status::ok;
  }

  Status block(float peak, BlockScale& output) const {
    if (!code_.supported()) {
      return Status::wrong_order;
    }
    if (!kernels::finite(peak)) {
      return Status::nonfinite;
    }
    if (peak < 0) {
      return Status::invalid_argument;
    }
    BlockScale scale;
    if (spec_.scaling == Scaling::mx) {
      double ratio = static_cast<double>(peak) / spec_.tensor_scale;
      int exponent = peak ? cast_detail::exponent(ratio) - detail::binary_exponent(code_.max_value) : 0;
      int selected = kernels::maximum(low_, kernels::minimum(high_, exponent));
      scale.raw = static_cast<uint8_t>(selected + 127);
      scale.saturated = exponent != selected;
    } else if (spec_.scaling == Scaling::nvfp4) {
      Encoding multiplier = encoding(Format::e4m3fn);
      double target = peak ? static_cast<double>(peak) / (spec_.tensor_scale * 6.0) : 1;
      uint32_t raw = cast_detail::positive(target, multiplier);
      scale.saturated = raw == 0 || target > multiplier.max_value;
      scale.raw = static_cast<uint8_t>(raw ? raw : 1);
    }
    Status status = detail::effective_scale(spec_, scale.raw, scale.value);
    if (status == Status::ok) {
      output = scale;
    }
    return status;
  }

  Status encode(float input, float scale, Lane& output, Statistics& stats) const {
    if (!code_.supported()) {
      return Status::wrong_order;
    }
    if (!kernels::finite(input) || !kernels::finite(scale)) {
      return Status::nonfinite;
    }
    if (scale <= 0) {
      return Status::invalid_argument;
    }
    double ratio = static_cast<double>(input) / scale;
    uint32_t raw;
    if (code_.integer()) {
      raw = cast_detail::integer(ratio, code_);
    } else {
      uint32_t sign = bits_of(input) >> 31 ? code_.sign() : 0;
      raw = sign | cast_detail::positive(__builtin_fabs(ratio), code_);
    }
    float restored = detail::decode_finite(raw, code_) * scale;
    if (!kernels::finite(restored)) {
      return Status::overflow;
    }
    float limit = code_.integer() && input < 0 ? static_cast<float>(code_.sign()) : code_.max_value;
    stats.clipped += __builtin_fabs(ratio) > limit;
    stats.underflow += input != 0 && restored == 0;
    stats.zeros += restored == 0;
    stats.input_peak = kernels::maximum(stats.input_peak, kernels::magnitude(input));
    stats.max_error = kernels::maximum(stats.max_error, kernels::magnitude(input - restored));
    output = {raw, restored};
    return Status::ok;
  }

private:
  Specification spec_;
  Encoding code_{};
  int low_ = 0;
  int high_ = 0;
};

} // namespace aigpu::quant::delayed

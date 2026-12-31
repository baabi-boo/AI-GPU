// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "writer.hpp"
#include "../../aigpu_dnn/summary.hpp"

namespace aigpu::blas::weights::detail {

struct Range {
  double low = 0;
  double high = 0;

  void add(float value) {
    low = kernels::minimum(low, double(value));
    high = kernels::maximum(high, double(value));
  }
};

struct Affine {
  float scale;
  uint32_t zero;
};

inline uint32_t nearest(double value, uint32_t limit) {
  if (value >= limit) {
    return limit;
  }
  if (value <= 0) {
    return 0;
  }
  uint32_t integer = static_cast<uint32_t>(value);
  double remainder = value - integer;
  return integer + (remainder > .5 || (remainder == .5 && (integer & 1)));
}

/// Use both halves of the signed range. An all-zero range uses an
/// exact unit multiplier. Rescale in double to keep subnormal endpoints
/// and opposite-signed maximum finite FP32 values representable.
inline Affine fit(const Shape& s, Range domain, double fraction) {
  uint32_t zero = canonical_zero(s);
  if (domain.low == domain.high) {
    return {1, zero};
  }
  uint32_t maximum = levels(s);
  double peak = kernels::maximum(-domain.low, domain.high);
  double scale;
  switch (s.encoding) {
  case AIGPU_WEIGHT_SIGNED:
    scale = kernels::maximum(-domain.low / zero, domain.high / (maximum - zero));
    break;
  case AIGPU_WEIGHT_AFFINE:
    scale = (domain.high - domain.low) / maximum;
    // Preserve exact half-integer zero points. Dividing by the
    // rounded scale first can move a tie to either side.
    zero = nearest((-domain.low * maximum) / (domain.high - domain.low), maximum);
    break;
  case AIGPU_WEIGHT_NF4:
    scale = peak;
    break;
  default:
    scale = peak / 6;
    break;
  }
  float rounded = static_cast<float>(scale * fraction);
  return {rounded > 0 ? rounded : quant::from_bits(1), zero};
}

/// Search the positive half of sign-magnitude FP4 or the entire
/// ordered NF4 table. Compare against exact FP64 midpoints and use
/// even raw codes on equality. Avoid an extra FP32 rounding of x/s.
inline uint32_t nearest_table(const Shape& s, double x) {
  bool fp4 = s.encoding == AIGPU_WEIGHT_E2M1;
  uint32_t sign = fp4 && x < 0 ? 8U : 0U;
  if (sign) {
    x = -x;
  }
  uint32_t first = 0;
  uint32_t last = fp4 ? 7 : 15;
  while (first < last) {
    uint32_t middle = (first + last) / 2;
    double a = unit(s.encoding, middle, 0);
    double b = unit(s.encoding, middle + 1, 0);
    double boundary = (a + b) * .5;
    if (x > boundary || (x == boundary && (middle & 1))) {
      first = middle + 1;
    } else {
      last = middle;
    }
  }
  return first | sign;
}

struct Sample {
  uint32_t code;
  float decoded;
};

inline Sample quantize(const Shape& s, Affine parameters, float value) {
  double x = double(value) / parameters.scale;
  uint32_t raw = s.encoding >= AIGPU_WEIGHT_NF4
               ? nearest_table(s, x) : nearest(x + parameters.zero, levels(s));
  for (;;) {
    float decoded = parameters.scale * unit(s.encoding, raw, parameters.zero);
    if (kernels::finite(decoded)) {
      return {raw, decoded};
    }
    // An extreme endpoint can round beyond FLT_MAX, e.g. when
    // scale is multiplied by a non-power-of-two integer. Walk one
    // level toward zero until the stored FP32 product is finite.
    if (s.encoding == AIGPU_WEIGHT_E2M1 || raw > parameters.zero) {
      --raw;
    } else {
      ++raw;
    }
  }
}

/// At most 32 exact exceptions per group. Keep the larger saliences
/// first, retaining the smaller local column on ties. Restore column
/// order before the sequential fitting and encoding passes.
class Exceptions {
public:
  void consider(size_t limit, size_t index, double salience) {
    size_t pos = count_;
    while (pos && scores_[pos - 1] < salience) {
      if (pos < limit) {
        scores_[pos] = scores_[pos - 1];
        indices_[pos] = indices_[pos - 1];
      }
      --pos;
    }
    if (pos < limit) {
      scores_[pos] = salience;
      indices_[pos] = static_cast<uint32_t>(index);
      count_ += count_ < limit;
    }
  }

  void order() {
    for (size_t i = 1; i < count_; ++i) {
      uint32_t value = indices_[i];
      size_t j = i;
      while (j && indices_[j - 1] > value) {
        indices_[j] = indices_[j - 1];
        --j;
      }
      indices_[j] = value;
    }
  }

  bool contains(size_t next, size_t local) const {
    return next < count_ && indices_[next] == local;
  }

private:
  double scores_[override_limit]{};
  uint32_t indices_[override_limit]{};
  size_t count_ = 0;
};

struct Loss {
  dnn::Total unweighted;
  dnn::Total weighted;
  Statistics totals{};

  void observe(float actual, float expected, double importance) {
    double error = double(actual) - expected;
    double squared = error * error;
    unweighted.add(squared);
    weighted.add(squared * importance);
    totals.zeros += actual == 0;
    totals.max_error = kernels::maximum(totals.max_error, __builtin_fabs(error));
  }

  Statistics statistics() const {
    Statistics result = totals;
    result.squared_error = unweighted.value();
    result.weighted_error = weighted.value();
    return result;
  }
};

} // namespace aigpu::blas::weights::detail

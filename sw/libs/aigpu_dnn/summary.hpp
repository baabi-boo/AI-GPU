// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "rows.hpp"

#include <math.h>

namespace aigpu::dnn {

/// Component-wise correction keeps low bits when positive and negative
/// terms of very different magnitudes are reduced in the same segment.
struct Total {
  double high = 0;
  double low = 0;

  void add(double term) {
    double next = high + term;
    if (__builtin_fabs(high) >= __builtin_fabs(term)) {
      low += (high - next) + term;
    } else {
      low += (term - next) + high;
    }
    high = next;
  }

  double value() const {
    return high + low;
  }

  void merge(const Total& other) {
    add(other.high);
    add(other.low);
  }

  bool valid() const {
    return __builtin_isfinite(high) && __builtin_isfinite(low) && __builtin_isfinite(value());
  }
};

/// Parallel Welford statistics. Fields are binary64 to handle both the
/// square of a maximal finite float and nearly constant rows.
struct alignas(8) Moments {
  uint64_t count = 0;
  double mean = 0;
  double centered = 0;
  double squares = 0;

  void add(float value) {
    double x = value;
    double delta = x - mean;
    ++count;
    mean += delta / static_cast<double>(count);
    centered += delta * (x - mean);
    squares += x * x;
  }

  Status check(uint64_t limit) const {
    if (count > limit || !__builtin_isfinite(mean) || !__builtin_isfinite(centered)
        || !__builtin_isfinite(squares) || centered < 0 || squares < 0
        || (!count && (mean != 0 || centered != 0 || squares != 0))
        || (count == 1 && centered != 0)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status merge(const Moments& other) {
    Status status = other.check(UINT64_MAX);
    if (status != Status::ok || !other.count) {
      return status;
    }
    if (!count) {
      *this = other;
      return Status::ok;
    }
    if (count > UINT64_MAX - other.count) {
      return Status::overflow;
    }
    Moments combined;
    combined.count = count + other.count;
    double delta = other.mean - mean;
    double ratio = static_cast<double>(other.count) / combined.count;
    combined.mean = mean + delta * ratio;
    combined.centered = centered + other.centered + delta * delta * count * ratio;
    combined.squares = squares + other.squares;
    if (combined.check(UINT64_MAX) != Status::ok) {
      return Status::overflow;
    }
    *this = combined;
    return Status::ok;
  }

  double variance() const {
    return count ? centered / count : 0;
  }

  double mean_square() const {
    return count ? squares / count : 0;
  }
};

enum class Reduction : uint8_t {
  sum,
  mean,
  minimum,
  maximum,
  variance,
  sample_variance,
  standard_deviation,
  l1,
  l2,
  rms,
  sum_square
};

inline bool valid(Reduction reduction) {
  return static_cast<uint8_t>(reduction) <= static_cast<uint8_t>(Reduction::sum_square);
}

/// Minimum and maximum ties favor the smaller absolute column index. The
/// sentinel UINT32_MAX is reserved for an empty selection.
struct alignas(8) Summary {
  Moments moments;
  Total total;
  double absolute = 0;
  float minimum = 0;
  float maximum = 0;
  uint32_t argmin = UINT32_MAX;
  uint32_t argmax = UINT32_MAX;

  void add(uint32_t column, float value) {
    extrema(column, value, column, value);
    moments.add(value);
    total.add(value);
    absolute += kernels::magnitude(value);
  }

  Status check(size_t begin, size_t end) const {
    if (begin > end || end > UINT32_MAX) {
      return Status::invalid_shape;
    }
    Status status = moments.check(end - begin);
    if (status != Status::ok || !total.valid() || !__builtin_isfinite(absolute)
        || absolute < 0 || !kernels::finite(minimum) || !kernels::finite(maximum)
        || minimum > maximum) {
      return Status::malformed;
    }
    if (!moments.count) {
      if (argmin != UINT32_MAX || argmax != UINT32_MAX || minimum || maximum
          || total.high || total.low || absolute) {
        return Status::malformed;
      }
    } else if (argmin < begin || argmin >= end || argmax < begin || argmax >= end
               || ((minimum == maximum) != (argmin == argmax))) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status merge(const Summary& other, size_t begin, size_t end) {
    Status status = other.check(begin, end);
    if (status != Status::ok || !other.moments.count) {
      return status;
    }
    Summary combined = *this;
    combined.extrema(other.argmin, other.minimum, other.argmax, other.maximum);
    status = combined.moments.merge(other.moments);
    if (status != Status::ok) {
      return status;
    }
    combined.total.merge(other.total);
    combined.absolute += other.absolute;
    if (!combined.total.valid() || !__builtin_isfinite(combined.absolute)) {
      return Status::overflow;
    }
    *this = combined;
    return Status::ok;
  }

  /// Empty selections produce zero. Sample variance needs two observations.
  Status value(Reduction reduction, double& result) const {
    switch (reduction) {
    case Reduction::sum:
      result = total.value();
      break;
    case Reduction::mean:
      result = moments.count ? total.value() / moments.count : 0;
      break;
    case Reduction::minimum:
      result = minimum;
      break;
    case Reduction::maximum:
      result = maximum;
      break;
    case Reduction::variance:
      result = moments.variance();
      break;
    case Reduction::sample_variance:
      if (moments.count < 2) {
        return Status::invalid_shape;
      }
      result = moments.centered / (moments.count - 1);
      break;
    case Reduction::standard_deviation:
      result = sqrt(moments.variance());
      break;
    case Reduction::l1:
      result = absolute;
      break;
    case Reduction::l2:
      result = sqrt(moments.squares);
      break;
    case Reduction::rms:
      result = sqrt(moments.mean_square());
      break;
    case Reduction::sum_square:
      result = moments.squares;
      break;
    default:
      return Status::unsupported;
    }
    return __builtin_isfinite(result) ? Status::ok : Status::overflow;
  }

private:
  void extrema(uint32_t low_index, float low, uint32_t high_index, float high) {
    if (!moments.count || low < minimum || (low == minimum && low_index < argmin)) {
      minimum = low;
      argmin = low_index;
    }
    if (!moments.count || high > maximum || (high == maximum && high_index < argmax)) {
      maximum = high;
      argmax = high_index;
    }
  }
};

static_assert(sizeof(Moments) == 32 && sizeof(Total) == 16 && sizeof(Summary) == 72);

} // namespace aigpu::dnn

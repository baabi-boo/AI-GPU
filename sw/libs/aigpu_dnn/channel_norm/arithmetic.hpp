// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::channel_norm::detail {

/// Centering may subtract two nearly equal means. Keep the quotient
/// remainder and multiply corrections through the covariance reduction.
inline Total compact(Total x) {
  double high = x.value();
  double low = __builtin_fabs(x.high) >= __builtin_fabs(x.low)
             ? (x.high - high) + x.low : (x.low - high) + x.high;
  return {high, low};
}

inline Total subtract(Total x, Total y) {
  x.add(-y.high);
  x.add(-y.low);
  return compact(x);
}

inline Total scale(Total x, double factor) {
  Total result;
  ffn::multiply(result, x.high, factor);
  ffn::multiply(result, x.low, factor);
  return compact(result);
}

inline Total product(Total x, Total y) {
  Total result;
  ffn::multiply(result, x.high, y.high);
  result.add(x.low * y.high);
  result.add(x.high * y.low);
  result.add(x.low * y.low);
  return compact(result);
}

inline Total divide(Total x, double count) {
  if (!count) {
    return {};
  }
  x = compact(x);
  double quotient = x.high / count;
  double remainder = fma(-quotient, count, x.high) + x.low;
  return compact({quotient, remainder / count});
}

struct Record {
  double count = 0;
  Total mean;
  Total variance;
  double inverse = 0;

  Total centered(double x) const {
    return subtract({x}, mean);
  }

  Total normalized(double x) const {
    return scale(centered(x), inverse);
  }

  bool valid(size_t limit) const {
    if (!(count >= 0 && count <= 0x1p53 && count <= limit)
        || double(uint64_t(count)) != count || !mean.valid()
        || !variance.valid() || variance.value() < 0 || !__builtin_isfinite(inverse)) {
      return false;
    }
    return count ? inverse > 0 : inverse == 0;
  }

  /// The population variance controls normalization. The running
  /// variance uses the sample correction only after all partitions
  /// for this record have been combined.
  Total unbiased() const {
    return count > 1 ? divide(scale(variance, count), count - 1) : Total{};
  }

  Status save(Span<double> storage, size_t key, size_t limit) const {
    if (!storage.data || key >= storage.size / Model::record_words) {
      return Status::insufficient_storage;
    }
    if (!valid(limit)) {
      return Status::overflow;
    }
    auto* row = storage.data + key * Model::record_words;
    row[0] = count;
    row[1] = mean.high;
    row[2] = mean.low;
    row[3] = variance.high;
    row[4] = variance.low;
    row[5] = inverse;
    return Status::ok;
  }

  static Status load(Span<double> storage, size_t key, size_t limit, Record& result) {
    if (!storage.data || key >= storage.size / Model::record_words) {
      return Status::insufficient_storage;
    }
    const auto* row = storage.data + key * Model::record_words;
    Record next{row[0], {row[1], row[2]}, {row[3], row[4]}, row[5]};
    if (!next.valid(limit)) {
      return Status::malformed;
    }
    result = next;
    return Status::ok;
  }
};

/// Forward partials hold the input mean and a centered sum of
/// squares. A projection reuses the same cells for input mean,
/// centered cross moment and mean weighted upstream.
struct Partial {
  double count = 0;
  Total mean;
  Total centered;
  Total gradient;

  Status save(Span<double> storage, size_t stride, size_t key) const {
    if (stride != Model::moment_words && stride != Model::covariance_words) {
      return Status::invalid_argument;
    }
    if (!storage.data || key >= storage.size / stride) {
      return Status::insufficient_storage;
    }
    if (!mean.valid() || !centered.valid() || !gradient.valid()) {
      return Status::overflow;
    }
    auto* row = storage.data + key * stride;
    row[0] = count;
    row[1] = mean.high;
    row[2] = mean.low;
    row[3] = centered.high;
    row[4] = centered.low;
    if (stride == Model::covariance_words) {
      row[5] = gradient.high;
      row[6] = gradient.low;
    }
    return Status::ok;
  }

  static Status load(Span<double> storage, size_t stride, size_t key, size_t limit, Partial& result) {
    if (stride != Model::moment_words && stride != Model::covariance_words) {
      return Status::invalid_argument;
    }
    if (!storage.data || key >= storage.size / stride) {
      return Status::insufficient_storage;
    }
    const auto* row = storage.data + key * stride;
    Partial p{row[0], {row[1], row[2]}, {row[3], row[4]}, {}};
    if (stride == Model::covariance_words) {
      p.gradient = {row[5], row[6]};
    }
    if (!(p.count >= 0 && p.count <= 0x1p53 && p.count <= limit)
        || double(uint64_t(p.count)) != p.count
        || !p.mean.valid() || !p.centered.valid() || !p.gradient.valid()) {
      return Status::malformed;
    }
    result = p;
    return Status::ok;
  }
};

struct Projection {
  Total mean;
  Total covariance;

  /// Keep epsilon separate until after the two projection terms
  /// cancel. For two observations their exact residual may be
  /// proportional to epsilon even when variance + epsilon rounds
  /// to variance in binary64.
  double apply(const Record& record, Total x, Total gradient, double epsilon, bool rms) const {
    Total centered = subtract(gradient, mean);
    double denominator = record.variance.value() + epsilon;
    // A singleton RMS record and a centered pair each have only one
    // degree of freedom. The two unregularized terms are identical,
    // even if the individually rounded products would differ.
    if (record.count == 1 || (record.count == 2 && !rms)) {
      return (centered.value() * epsilon / denominator) * record.inverse;
    }
    Total numerator = subtract(product(centered, record.variance), product(x, covariance));
    numerator.merge(scale(centered, epsilon));
    return (numerator.value() / denominator) * record.inverse;
  }

  Status save(Span<double> storage, size_t key) const {
    if (!storage.data || key >= storage.size / Model::projection_words) {
      return Status::insufficient_storage;
    }
    if (!mean.valid() || !covariance.valid()) {
      return Status::overflow;
    }
    auto* row = storage.data + key * Model::projection_words;
    row[0] = mean.high;
    row[1] = mean.low;
    row[2] = covariance.high;
    row[3] = covariance.low;
    return Status::ok;
  }

  static Status load(Span<double> storage, size_t key, Projection& result) {
    if (!storage.data || key >= storage.size / Model::projection_words) {
      return Status::insufficient_storage;
    }
    const auto* row = storage.data + key * Model::projection_words;
    Projection next{{row[0], row[1]}, {row[2], row[3]}};
    if (!next.mean.valid() || !next.covariance.valid()) {
      return Status::malformed;
    }
    result = next;
    return Status::ok;
  }
};

} // namespace aigpu::dnn::channel_norm::detail

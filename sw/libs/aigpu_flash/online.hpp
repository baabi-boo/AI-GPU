// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "scores.hpp"

namespace aigpu::flash {

/// Coefficients for rescaling the existing numerator and incorporating
/// another numerator, both relative to the new common maximum.
struct Blend {
  double before = 0;
  double incoming = 0;
};

/// Keep one maximum separate from the remaining mass. This retains a
/// nonzero entropy for highly concentrated rows. Gap is the unnormalized
/// first moment of (maximum - score), relative to the same maximum.
struct alignas(8) Normalizer {
  double maximum = 0;
  double tail = 0;
  double gap = 0;
  uint32_t count = 0;
  uint32_t argmax = UINT32_MAX;

  double mass() const {
    return count ? 1 + tail : 0;
  }

  double probability(double value) const {
    return count ? exp(value - maximum) / mass() : 0;
  }

  double log_probability(double value) const {
    return count ? (value - maximum) - log1p(tail) : 0;
  }

  double log_partition() const {
    return count ? maximum + log1p(tail) : 0;
  }

  double entropy() const {
    return count ? log1p(tail) + gap / mass() : 0;
  }

  Status check(size_t first, size_t stop) const {
    if (first > stop || stop > UINT32_MAX) {
      return Status::invalid_shape;
    }
    if (!count) {
      return maximum == 0 && tail == 0 && gap == 0 && argmax == UINT32_MAX
          ? Status::ok : Status::malformed;
    }
    if (argmax < first || argmax >= stop || count > stop - first
        || !__builtin_isfinite(maximum) || !__builtin_isfinite(tail)
        || !__builtin_isfinite(gap) || tail < 0 || tail > count - 1 || gap < 0
        || (count == 1 && gap != 0)) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status push(size_t key, double score, Blend& blend) {
    if (key >= UINT32_MAX || count == UINT32_MAX || !__builtin_isfinite(score)) {
      return Status::overflow;
    }
    if (!count) {
      maximum = score;
      argmax = static_cast<uint32_t>(key);
      blend = {0, 1};
    } else if (score > maximum) {
      double distance = score - maximum;
      double scale = exp(-distance);
      gap = scale == 0 ? 0 : (gap + distance * mass()) * scale;
      tail = mass() * scale;
      maximum = score;
      argmax = static_cast<uint32_t>(key);
      blend = {scale, 1};
    } else {
      double distance = maximum - score;
      double scale = exp(-distance);
      if (scale != 0) {
        gap += distance * scale;
      }
      tail += scale;
      if (score == maximum && key < argmax) {
        argmax = static_cast<uint32_t>(key);
      }
      blend = {1, scale};
    }
    ++count;
    return __builtin_isfinite(gap) ? Status::ok : Status::overflow;
  }

  Status merge(const Normalizer& other, Blend& blend) {
    Status status = other.check(0, UINT32_MAX);
    if (status != Status::ok) {
      return status;
    }
    if (!other.count) {
      blend = {1, 0};
      return Status::ok;
    }
    if (!count) {
      *this = other;
      blend = {0, 1};
      return Status::ok;
    }
    if (other.count > UINT32_MAX - count) {
      return Status::overflow;
    }
    bool promote = other.maximum > maximum
                || (other.maximum == maximum && other.argmax < argmax);
    const auto& large = promote ? other : *this;
    const auto& small = promote ? *this : other;
    double distance = large.maximum - small.maximum;
    double scale = exp(-distance);
    double moment = scale == 0 ? 0 : (small.gap + distance * small.mass()) * scale;
    double total = large.tail + scale * small.mass();
    double combined = large.gap + moment;
    if (!__builtin_isfinite(combined)) {
      return Status::overflow;
    }
    blend = promote ? Blend{scale, 1} : Blend{1, scale};
    *this = {large.maximum, total, combined, count + other.count, large.argmax};
    return Status::ok;
  }
};

/// A generation belongs to one immutable set of Q/K/V, controls and masks.
/// Row and extent metadata detect displaced, missing or incompatible tape.
struct alignas(8) Record {
  Normalizer weights;
  uint64_t generation = 0;
  double scale = 0;
  double slope = 0;
  uint32_t row = 0;
  uint32_t position = 0;
  uint32_t first = 0;
  uint32_t stop = 0;
  float cap = 0;
  float dropout = 0;

  static Record begin(const Rules& rules, const Row& query, Interval range) {
    Record record;
    record.generation = rules.generation;
    record.scale = query.scale;
    record.slope = query.slope;
    record.row = query.query.row;
    record.position = query.query.position;
    record.first = static_cast<uint32_t>(range.begin);
    record.stop = static_cast<uint32_t>(range.end);
    record.cap = rules.scoring.cap;
    record.dropout = rules.dropout.multiplier;
    return record;
  }

  Status check(const Rules& rules, const Row& query, Interval expected) const {
    if (!generation) {
      return Status::incomplete;
    }
    if (generation != rules.generation || row != query.query.row || position != query.query.position
        || first != expected.begin || stop != expected.end || cap != rules.scoring.cap
        || dropout != rules.dropout.multiplier || scale != query.scale || slope != query.slope) {
      return Status::wrong_order;
    }
    Status status = weights.check(first, stop);
    if (status != Status::ok) {
      return status;
    }
    if (weights.count && (!query.visible.includes(weights.argmax)
        || weights.count > query.query.sequence.keys)) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// Bounded storage for an output feature strip. The number of keys is
/// unrestricted by this buffer. Partitions can be merged in key order.
class Accumulator {
public:
  void clear() {
    normalization_ = {};
    for (auto& lane : sums_) {
      lane = {};
    }
  }

  const Normalizer& weights() const {
    return normalization_;
  }

  double numerator(size_t lane) const {
    return sums_[lane].value();
  }

  Status normalize(size_t count, float* output) const {
    if (!count || count > tensor::chunk_width || !output) {
      return Status::invalid_argument;
    }
    for (size_t lane = 0; lane < count; ++lane) {
      double value = weights().count ? numerator(lane) / weights().mass() : 0;
      Status status = narrow(value, output[lane]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  template <typename Source>
  Status append(const Source& source, const Row& row, size_t key, Strip strip) {
    if (!strip.count || strip.count > tensor::chunk_width || strip.first > SIZE_MAX - strip.count) {
      return Status::invalid_shape;
    }
    Score score;
    Status status = source.score(row, key, score);
    if (status != Status::ok) {
      return status;
    }
    Blend blend;
    status = normalization_.push(key, score.value, blend);
    if (status != Status::ok) {
      return status;
    }
    double weight = blend.incoming * row.factor(key);
    for (size_t i = 0; i < strip.count; ++i) {
      if (blend.before != 1) {
        sums_[i].high *= blend.before;
        sums_[i].low *= blend.before;
      }
      if (weight != 0) {
        double value;
        status = source.value(row.query, key, strip.first + i, value);
        if (status != Status::ok) {
          return status;
        }
        sums_[i].add(weight * value);
        if (!sums_[i].valid()) {
          return Status::overflow;
        }
      }
    }
    return Status::ok;
  }

  template <typename Source>
  Status accumulate(const Source& source, const Row& row, Interval keys, Strip strip) {
    if (!strip.count || strip.count > tensor::chunk_width || keys.begin > keys.end) {
      return Status::invalid_shape;
    }
    return row.visible.visit(keys, [&](size_t key) {
      return append(source, row, key, strip);
    });
  }

  Status merge(const Normalizer& other, Span<const double> numerators) {
    if (!numerators.size || numerators.size > tensor::chunk_width) {
      return Status::invalid_shape;
    }
    Status status = numerators.check(numerators.size);
    if (status != Status::ok) {
      return status;
    }
    Blend blend;
    status = normalization_.merge(other, blend);
    if (status != Status::ok) {
      return status;
    }
    for (size_t lane = 0; lane < numerators.size; ++lane) {
      double contribution = numerators[lane];
      if (!__builtin_isfinite(contribution) || (!other.count && contribution != 0)) {
        return Status::malformed;
      }
      sums_[lane].high *= blend.before;
      sums_[lane].low *= blend.before;
      sums_[lane].add(blend.incoming * contribution);
      if (!sums_[lane].valid()) {
        return Status::overflow;
      }
    }
    return Status::ok;
  }

private:
  Normalizer normalization_;
  dnn::Total sums_[tensor::chunk_width];
};

static_assert(sizeof(Normalizer) == 32 && sizeof(Record) == 80);

} // namespace aigpu::flash

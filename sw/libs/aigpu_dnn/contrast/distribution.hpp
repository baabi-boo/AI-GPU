// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pair.hpp"

namespace aigpu::dnn::contrast::detail {

/// First scan for the exact peak location. The replay can then
/// omit one peak term from each exponential sum, preserving tails
/// smaller than an ulp at one.
struct Peak {
  Total value{};
  size_t index = 0;
  size_t count = 0;

  void consider(size_t column, Total score) {
    if (!count || difference(score, value).value() > 0) {
      value = score;
      index = column;
    }
    ++count;
  }

  bool precedes(size_t column, Total score) const {
    double gap = difference(score, value).value();
    return gap > 0 || (gap == 0 && column < index);
  }

  double gap(Total score) const {
    return difference(score, value).value();
  }
};

struct Distribution {
  Peak peak;
  double log_mass = 0;
  double mean_gap = 0;
  double mean_change = 0;

  double probability(Total score) const {
    return exp(peak.gap(score) - log_mass);
  }

  /// p(j) - 1/n using a centered expm1 near a flat distribution.
  /// A direct subtraction would erase tiny but representable logits
  /// under a large upstream. Use ordinary exponentials in the tail.
  double centered(Total score) const {
    double delta = peak.gap(score);
    if (delta > -.5) {
      return (expm1(delta) - mean_change)*exp(-log_mass);
    }
    return exp(delta - log_mass) - 1./peak.count;
  }

  void store(double* words) const {
    words[0] = peak.value.high;
    words[1] = peak.value.low;
    words[2] = peak.index;
    words[3] = peak.count;
    words[4] = log_mass;
    words[5] = mean_gap;
    words[6] = mean_change;
  }

  static Status load(const double* words, size_t n, Distribution& result) {
    double index = words[2];
    double count = words[3];
    if (!(index >= 0 && index < n && index <= UINT32_MAX) || uint32_t(index) != index
        || !(count >= 0 && count <= n && count <= UINT32_MAX) || uint32_t(count) != count) {
      return Status::malformed;
    }
    Distribution row{{{words[0], words[1]}, size_t(index), size_t(count)},
                     words[4], words[5], words[6]};
    if (!row.peak.value.valid() || !__builtin_isfinite(row.log_mass) || row.log_mass < 0
        || !__builtin_isfinite(row.mean_gap) || row.mean_gap < 0
        || !(row.mean_change >= -1 && row.mean_change <= 0)) {
      return Status::malformed;
    }
    result = row;
    return Status::ok;
  }
};

struct Terms {
  Total tail;
  Total gaps;
  Total changes;

  double add(const Peak& peak, size_t index, Total score) {
    if (index == peak.index) {
      return 1;
    }
    double delta = peak.gap(score);
    double term = exp(delta);
    tail.add(term);
    gaps.add(-delta);
    changes.add(expm1(delta));
    return term;
  }

  Distribution finish(Peak peak) const {
    if (!peak.count) {
      return {};
    }
    return {peak, log1p(tail.value()), gaps.value()/peak.count, changes.value()/peak.count};
  }
};

struct Partition {
  Distribution all;
  Distribution positives;
  double negative_mass = 0;
  double loss = 0;

  bool matched() const {
    return positives.peak.count > 0;
  }

  double positive_mass() const {
    if (!matched()) {
      return 0;
    }
    double delta = all.peak.gap(positives.peak.value);
    return exp(delta + (positives.log_mass - all.log_mass));
  }

  Status objective(const Model& model) {
    if (!matched()) {
      return Status::ok;
    }
    double gap = -all.peak.gap(positives.peak.value);
    double target;
    if (model.has(AIGPU_CONTRAST_SET)) {
      // The lost mass may be far smaller than one. Conversely the
      // target probability can underflow even when its log is finite.
      target = negative_mass < .5 ? -log1p(-negative_mass)
                                  : gap + (all.log_mass - positives.log_mass);
    } else {
      target = gap + all.log_mass + positives.mean_gap;
    }
    double uniform = all.mean_gap + all.log_mass;
    double alpha = model.config.smoothing;
    loss = (1-alpha)*target + alpha*uniform;
    return __builtin_isfinite(loss) && loss >= 0 ? Status::ok : Status::overflow;
  }

  /// For a positive candidate, p_all - p_positive equals
  /// -P(negative) * p_positive. This retains the peak derivative
  /// when the positive set already carries almost all probability.
  double derivative(const Model& model, Total score, bool positive) const {
    if (!matched()) {
      return 0;
    }
    double base;
    if (positive) {
      base = -negative_mass * positives.probability(score);
      if (!model.has(AIGPU_CONTRAST_SET)) {
        base += positives.centered(score);
      }
    } else {
      base = all.probability(score);
    }
    double alpha = model.config.smoothing;
    return (1-alpha)*base + alpha*all.centered(score);
  }

  void save(const Data& data, size_t index) const {
    auto address = data.temporary(Partitions).data + index*Model::row_words;
    all.store(address);
    positives.store(address+Model::distribution_words);
    address[Model::row_words-2] = negative_mass;
    address[Model::row_words-1] = loss;
  }

  static Status load(const Data& data, Index index, Partition& out) {
    size_t row = index.position(data.model);
    size_t n = index.candidates(data.model);
    auto p = data.temporary(Partitions).data + row*Model::row_words;
    auto status = Distribution::load(p, n, out.all);
    if (status == Status::ok) {
      status = Distribution::load(p+Model::distribution_words, n, out.positives);
    }
    if (status != Status::ok) {
      return status;
    }
    out.negative_mass = p[Model::row_words-2];
    out.loss = p[Model::row_words-1];
    if (!(out.negative_mass >= 0 && out.negative_mass <= 1)
        || !__builtin_isfinite(out.loss) || out.loss < 0
        || out.positives.peak.count > out.all.peak.count) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

static_assert(Model::distribution_words == 7 && Model::row_words == 16);

} // namespace aigpu::dnn::contrast::detail

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "target.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::ctc {

/// An affine score can include a common bias far larger than any
/// differences across classes. Center before rounding the low term.
struct Emission {
  const float* scores;
  const float* bias;
  size_t classes;
  uint32_t kind;
  double scale;
  double cap;

  static Emission at(const Data& data, size_t row) {
    const auto& c = data.model.config;
    return {data.source(Scores).data + row * c.classes, data.source(Bias).data,
            c.classes, c.kind, c.scale, c.cap};
  }

  Total affine(size_t column) const {
    Total result{scale * scores[column], 0};
    if (bias) {
      result.add(bias[column]);
    }
    return result;
  }

  /// tanh(x)-tanh(y) factors into tanh(x-y) times a positive
  /// weight. Form x-y from both affine components and use separate
  /// logistic tails for the weight when both inputs saturate.
  Total centered(Total value, Total peak) const {
    Total delta = difference(value, peak);
    if (!cap) {
      return delta;
    }
    auto x = ffn::Logistic::evaluate(2 * value.value() / cap);
    auto y = ffn::Logistic::evaluate(2 * peak.value() / cap);
    double weight = 2 * (x.high * y.low + x.low * y.high);
    return {cap * tanh(delta.value() / cap) * weight, 0};
  }

  double slope(size_t column) const {
    if (!cap) {
      return 1;
    }
    auto p = ffn::Logistic::evaluate(2 * affine(column).value() / cap);
    return 4 * p.high * p.low;
  }

  Status check() const {
    for (size_t i = 0; i < classes; ++i) {
      if (!kernels::finite(scores[i]) || (bias && !kernels::finite(bias[i]))) {
        return Status::nonfinite;
      }
      if (kind != AIGPU_CTC_LOGITS && scores[i] > 0) {
        return Status::invalid_argument;
      }
    }
    return Status::ok;
  }
};

struct Normalizer {
  Total peak;
  double log_mass = 0;
  uint32_t column = 0;

  Total log_probability(const Emission& row, size_t index) const {
    Total score = row.centered(row.affine(index), peak);
    score.add(-log_mass);
    return score;
  }

  void store(double* record) const {
    record[0] = peak.high;
    record[1] = peak.low;
    record[2] = log_mass;
    record[3] = column;
  }

  static Status load(const double* record, size_t classes, Normalizer& result) {
    Normalizer next{{record[0], record[1]}, record[2], 0};
    double index = record[3];
    if (!next.peak.valid() || !__builtin_isfinite(next.log_mass) || next.log_mass < 0
        || !(index >= 0 && index < classes && index <= UINT32_MAX)
        || static_cast<uint32_t>(index) != index) {
      return Status::malformed;
    }
    next.column = static_cast<uint32_t>(index);
    result = next;
    return Status::ok;
  }
};

/// Forward likelihoods close to one lose their most useful bits when
/// formed as a log-sum of accepting paths. Rejection is the disjoint
/// union of first mismatches and prefixes unfinished at the last frame.
/// A state licenses at most three classes. Keeping the top three and
/// the residual separately gives a stable excluded mass in constant
/// time even when legal emissions account for almost the entire row.
class Distribution {
public:
  Status evaluate(const Emission& row) {
    Status status = row.check();
    if (status != Status::ok) {
      return status;
    }
    *this = {};
    if (row.kind != AIGPU_CTC_LOGITS) {
      return Status::ok;
    }
    for (size_t i = 0; i < row.classes; ++i) {
      insert(static_cast<uint32_t>(i), row.affine(i));
    }
    if (!count_) {
      return Status::invalid_shape;
    }
    normalizer.peak = best_[0];
    normalizer.column = indices_[0];
    for (size_t i = 0; i < row.classes; ++i) {
      if (!top(i)) {
        tail_.add(mass(row, row.affine(i)));
      }
    }
    Total lower = tail_;
    leading_[0] = 1;
    for (size_t i = 1; i < count_; ++i) {
      leading_[i] = mass(row, best_[i]);
      lower.add(leading_[i]);
    }
    normalizer.log_mass = log1p(lower.value());
    inverse_ = 1 / (1 + lower.value());
    return __builtin_isfinite(normalizer.log_mass) ? Status::ok : Status::overflow;
  }

  double excluded(const Emission& row, const Choices& legal) const {
    if (legal.count == row.classes) {
      return 0;
    }
    if (!legal.count) {
      return 1;
    }
    Total rest = tail_;
    for (size_t i = 0; i < legal.count; ++i) {
      uint32_t label = legal.classes[i];
      if (!top(label)) {
        rest.add(-mass(row, row.affine(label)));
      }
    }
    for (size_t i = 0; i < count_; ++i) {
      if (!legal.contains(indices_[i])) {
        rest.add(leading_[i]);
      }
    }
    return rest.value() * inverse_;
  }

  Normalizer normalizer;

private:
  uint32_t indices_[3]{};
  Total best_[3]{};
  double leading_[3]{};
  size_t count_ = 0;
  Total tail_;
  double inverse_ = 1;

  bool top(size_t index) const {
    for (size_t i = 0; i < count_; ++i) {
      if (indices_[i] == index) {
        return true;
      }
    }
    return false;
  }

  void insert(uint32_t index, Total score) {
    size_t destination = count_;
    while (destination && difference(score, best_[destination - 1]).value() > 0) {
      if (destination < 3) {
        best_[destination] = best_[destination - 1];
        indices_[destination] = indices_[destination - 1];
      }
      --destination;
    }
    if (destination < 3) {
      if (count_ < 3) {
        ++count_;
      }
      best_[destination] = score;
      indices_[destination] = index;
    }
  }

  double mass(const Emission& row, Total score) const {
    return exp(row.centered(score, normalizer.peak).value());
  }
};

} // namespace aigpu::dnn::ctc

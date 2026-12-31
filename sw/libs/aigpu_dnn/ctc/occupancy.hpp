// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "trace.hpp"

namespace aigpu::dnn::ctc::detail {

/// beta covers frames strictly after this emission. For each class
/// accumulate the path mass with the emission left out. One reverse
/// traversal computes both the branch totals and the previous beta.
inline void retreat(const Target& target, const Paths& prefix, const Paths& suffix,
                    const Paths& next, const Paths& branches, size_t time,
                    const Emission& row, const Normalizer& normalizer) {
  next.clear();
  branches.clear();
  for (size_t s = 0; s < target.states(); ++s) {
    if (!target.allowed(s, time)) {
      continue;
    }
    Path future = suffix.get(s);
    if (!future.reachable()) {
      continue;
    }
    uint32_t column = target.label(s);
    Path prior = target.incoming(prefix, s);
    branches.add(column, prior.combine(future));
    Path edge = future.extend(normalizer.log_probability(row, column));
    next.add(s, edge);
    if (s) {
      next.add(s - 1, edge);
      if (target.skip(s)) {
        next.add(s - 2, edge);
      }
    }
  }
}

struct Occupancy {
  double posterior = 0;
  double gradient = 0;

  static Status evaluate(uint32_t kind, Total emission, Path branch, Path likelihood,
                         Occupancy& result) {
    if (!likelihood.reachable() || !likelihood.valid() || !branch.valid() || !emission.valid()) {
      return Status::malformed;
    }
    double probability = exp(emission.value());
    Occupancy next;
    if (!branch.reachable()) {
      next.gradient = kind == AIGPU_CTC_LOG_PROBS ? 0 : probability;
    } else {
      Total ratio = difference(branch.log, likelihood.log);
      double delta = ratio.value();
      ratio.merge(emission);
      next.posterior = exp(ratio.value());
      if (kind == AIGPU_CTC_LOG_PROBS) {
        next.gradient = -next.posterior;
      } else if (__builtin_fabs(delta) < .5) {
        // A common case is a peaked frame that can be deleted from
        // the transcript with almost no change to the conditional.
        next.gradient = -probability * expm1(delta);
      } else {
        next.gradient = probability - next.posterior;
      }
    }
    if (!__builtin_isfinite(next.posterior) || !__builtin_isfinite(next.gradient)) {
      return Status::overflow;
    }
    result = next;
    return Status::ok;
  }
};

class FrameGradient {
public:
  FrameGradient(const Data& data, const Trace& trace, Metrics& metrics)
      : data_(data), trace_(trace), metrics_(metrics), factor_(trace.upstream() * trace.weight()) {}

  Status emit(size_t time, const Emission& row, const Normalizer& norm,
              const Paths& branches, const Path& likelihood) {
    const auto& model = data_.model;
    bool derivative = model.has(AIGPU_CTC_D_SCORES | AIGPU_CTC_D_BIAS);
    bool center = row.kind == AIGPU_CTC_LOGITS && norm.log_mass < .6931471805599453;
    Total remainder;
    for (size_t i = 0; i < row.classes; ++i) {
      Occupancy value;
      auto logp = norm.log_probability(row, i);
      Status status = Occupancy::evaluate(row.kind, logp, branches.get(i), likelihood, value);
      if (status != Status::ok) {
        return status;
      }
      if (model.has(AIGPU_CTC_POSTERIOR)) {
        status = data_.write(Posterior, trace_.index(time, i), value.posterior, metrics_);
        if (status != Status::ok) {
          return status;
        }
      }
      if (derivative && (!center || i != norm.column)) {
        remainder.add(value.gradient);
        status = write(time, row, i, value.gradient);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    // Softmax derivatives sum to zero before the affine and softcap
    // chain. Recover the dominant derivative from the smaller terms.
    if (derivative && center) {
      return write(time, row, norm.column, -remainder.value());
    }
    return Status::ok;
  }

  Status padding(size_t first) {
    const auto& model = data_.model;
    const auto& c = model.config;
    for (size_t t = first; t < c.tokens; ++t) {
      for (size_t i = 0; i < c.classes; ++i) {
        size_t at = trace_.index(t, i);
        Status status = Status::ok;
        if (model.has(AIGPU_CTC_POSTERIOR)) {
          status = data_.write(Posterior, at, 0, metrics_);
        }
        if (status == Status::ok && model.has(AIGPU_CTC_D_SCORES)) {
          status = data_.write(ScoreGradient, at, 0, metrics_);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  const Data& data_;
  const Trace& trace_;
  Metrics& metrics_;
  double factor_;

  Status write(size_t time, const Emission& row, size_t column, double gradient) {
    double base = factor_ * row.slope(column);
    if (data_.model.has(AIGPU_CTC_D_BIAS)) {
      auto partials = trace_.bias();
      Total sum = partials.get(column).log;
      ffn::multiply(sum, base, gradient);
      partials.set(column, Path{sum});
    }
    if (data_.model.has(AIGPU_CTC_D_SCORES)) {
      double value = base * row.scale * gradient;
      return data_.write(ScoreGradient, trace_.index(time, column), value, metrics_);
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::ctc::detail

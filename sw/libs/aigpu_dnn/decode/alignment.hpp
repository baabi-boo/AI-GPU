// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "batch.hpp"

namespace aigpu::dnn::decode::detail {

/// Decode one returned prefix or forced transcript independently of
/// the search frontier. Scores here use only acoustic probabilities.
struct Trellis {
  const Sequence& batch;
  Transcript text;
  size_t labels;

  size_t states() const {
    return labels * 2 + 1;
  }

  size_t finals() const {
    return labels ? states() - 2 : 0;
  }

  uint32_t symbol(size_t state) const {
    return state & 1 ? text.at(state / 2) : batch.config.blank;
  }

  bool skip(size_t state) const {
    return (state & 1) && state >= 3 && symbol(state) != symbol(state - 2);
  }

  bool allowed(size_t state, size_t time) const {
    return batch.target.allowed(state, time);
  }

  Paths scores(size_t bank, size_t time) const {
    size_t index = 2 * bank + time % 2;
    auto* base = batch.slice(Scores) + index * batch.model.states() * 2;
    return {base, states()};
  }

  Paths checkpoint(size_t chunk) const {
    double* base = batch.slice(Checkpoints) + chunk * batch.model.states() * 2;
    return {base, states()};
  }

  double* markers(size_t step) const {
    return batch.slice(Markers) + batch.model.states() * step;
  }

  /// Distinct predecessor paths can arrive at the same state. For the
  /// best-path tie choose stay, advance, skip in that order.
  static Path best(const Paths& previous, size_t state, bool permit, size_t& choice) {
    Path result = previous.get(state);
    choice = 0;
    size_t bound = permit ? 2 : (state ? 1 : 0);
    for (size_t delta = 1; delta <= bound; ++delta) {
      Path candidate = previous.get(state - delta);
      if (candidate.greater(result)) {
        result = candidate;
        choice = delta;
      }
    }
    return result;
  }

  /// Compute both semirings together. During replay, only max-product
  /// and the transition choices are needed.
  void advance(size_t time, const Emission& row, const Normalizer& norm, double* choices) const {
    Paths prior = scores(0, time);
    Paths next = scores(0, time + 1);
    Paths alpha = scores(1, time);
    Paths sum = scores(1, time + 1);
    for (size_t state = 0; state < states(); ++state) {
      bool legal = allowed(state, time);
      bool jump = skip(state);
      size_t delta = 0;
      Path selected;
      Path combined;
      if (legal) {
        Total emission = norm.log_probability(row, symbol(state));
        selected = best(prior, state, jump, delta).extend(emission);
        if (!choices) {
          combined = alpha.get(state);
          if (state) {
            combined.join(alpha.get(state - 1));
          }
          if (jump) {
            combined.join(alpha.get(state - 2));
          }
          combined = combined.extend(emission);
        }
      }
      next.set(state, selected);
      if (choices) {
        choices[state] = selected.reachable() ? static_cast<double>(delta) : -1;
      } else {
        sum.set(state, combined);
      }
    }
  }

  /// For a nearly certain transcript, probabilities of disjoint first
  /// mismatches retain the small difference from unit likelihood.
  void excluded(size_t time, const Emission& row, const ctc::Distribution& distribution,
                Total& rejected) const {
    Paths alpha = scores(1, time);
    for (size_t origin = 0; origin < states(); ++origin) {
      Path prior = alpha.get(origin);
      if (!prior.reachable()) {
        continue;
      }
      ctc::Choices choices;
      for (size_t delta = 0; delta < 3 && origin + delta < states(); ++delta) {
        size_t s = origin + delta;
        if ((delta < 2 || skip(s)) && allowed(s, time)) {
          choices.classes[choices.count++] = symbol(s);
        }
      }
      double missing = distribution.excluded(row, choices);
      if (missing > 0) {
        ffn::multiply(rejected, prior.mass(), missing);
      }
    }
  }

  Status replay(size_t begin, size_t end) const {
    scores(0, begin).copy(checkpoint(begin / batch.config.stride));
    for (size_t time = begin; time < end; ++time) {
      Normalizer norm;
      Status status = batch.restore(time, norm);
      if (status != Status::ok) {
        return status;
      }
      advance(time, batch.emission(time), norm, markers(time - begin));
    }
    return Status::ok;
  }
};

struct AlignmentScore {
  Path viterbi;
  Path likelihood;
  size_t last = 0;

  Status compute(const Trellis& graph) {
    const auto& batch = graph.batch;
    size_t frames = batch.target.frames;
    auto best = graph.scores(0, 0);
    best.clear();
    best.set(0, Path::unit());
    graph.scores(1, 0).copy(best);
    Total rejected;
    bool natural = batch.config.kind == AIGPU_CTC_LOGITS;
    for (size_t t = 0; t < frames; ++t) {
      if (!(t % batch.config.stride)) {
        graph.checkpoint(t / batch.config.stride).copy(graph.scores(0, t));
      }
      auto row = batch.emission(t);
      Normalizer norm;
      if (natural && rejected.value() < .5) {
        ctc::Distribution distribution;
        Status status = distribution.evaluate(row);
        if (status != Status::ok) {
          return status;
        }
        graph.excluded(t, row, distribution, rejected);
        norm = distribution.normalizer;
      } else {
        Status status = batch.restore(t, norm);
        if (status != Status::ok) {
          return status;
        }
      }
      graph.advance(t, row, norm, nullptr);
    }

    Paths terminal = graph.scores(0, frames);
    Paths all = graph.scores(1, frames);
    Path maximum;
    Path mass;
    for (size_t s = graph.finals(); s < graph.states(); ++s) {
      Path state = terminal.get(s);
      if (state.greater(maximum)) {
        maximum = state;
        last = s;
      }
      mass.join(all.get(s));
    }
    if (!maximum.valid() || !mass.valid() || maximum.reachable() != mass.reachable()) {
      return Status::overflow;
    }
    if (natural && mass.reachable() && mass.log.value() > -.7 && rejected.value() < .5) {
      for (size_t s = 0; s < graph.finals(); ++s) {
        rejected.add(all.get(s).mass());
      }
      if (rejected.value() >= 0 && rejected.value() < .5) {
        mass = Path{{log1p(-rejected.value()), 0}};
      }
    }
    viterbi = maximum;
    likelihood = mass;
    return Status::ok;
  }
};

} // namespace aigpu::dnn::decode::detail

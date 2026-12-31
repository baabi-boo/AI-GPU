// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "trace.hpp"

namespace aigpu::dnn::ctc {

namespace detail {

class Prefix {
public:
  Status score(const Model& model, const Trace& trace) {
    Paths previous = trace.rolling(0);
    previous.clear();
    previous.set(0, Path::unit());
    const auto& target = trace.target;
    const auto& c = model.config;
    bool natural = c.kind == AIGPU_CTC_LOGITS;
    bool feasible = target.minimum_frames() <= target.frames;
    Total rejected;
    for (size_t t = 0; t < target.frames; ++t) {
      Emission row = trace.emission(t);
      if (!feasible) {
        // ZERO_INFINITY only remaps unreachable transcripts.
        // Invalid supplied log probabilities remain an error.
        Status status = row.check();
        if (status != Status::ok) {
          return status;
        }
        continue;
      }
      Distribution distribution;
      Status status = distribution.evaluate(row);
      if (status != Status::ok) {
        return status;
      }
      trace.save(t, distribution.normalizer);
      if (c.stride && !(t % c.stride)) {
        trace.checkpoint(t / c.stride).copy(previous);
      }
      if (natural && rejected.value() < .5) {
        reject(target, previous, t, row, distribution, rejected);
      }
      Paths next = trace.rolling((t + 1) % 2);
      advance(target, previous, next, t, row, distribution.normalizer);
      previous = next;
    }
    Path result = feasible ? target.finish(previous) : Path{};
    if (result.reachable()) {
      if (natural && result.log.value() > -.7 && rejected.value() < .5) {
        for (size_t state = 0; state < target.finals(); ++state) {
          rejected.add(previous.get(state).mass());
        }
        if (rejected.value() >= 0 && rejected.value() < .5) {
          result = Path{{log1p(-rejected.value()), 0}};
        }
      }
      if (!result.valid()) {
        return Status::overflow;
      }
    } else if (!model.has(AIGPU_CTC_ZERO_INFINITY)) {
      return Status::rejected;
    }
    trace.record(result);
    return Status::ok;
  }

private:
  static void reject(const Target& target, const Paths& previous, size_t time,
                     const Emission& row, const Distribution& distribution, Total& rejected) {
    for (size_t s = 0; s < previous.count; ++s) {
      Path prefix = previous.get(s);
      if (!prefix.reachable()) {
        continue;
      }
      auto choices = Choices::after(target, s, time);
      double probability = distribution.excluded(row, choices);
      if (probability > 0) {
        ffn::multiply(rejected, prefix.mass(), probability);
      }
    }
  }
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Trace trace(data, b);
      Status status = trace.open();
      if (status == Status::ok) {
        status = Prefix{}.score(data.model, trace);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Forward = batch::Pass<Model, detail::Forward>;

} // namespace aigpu::dnn::ctc

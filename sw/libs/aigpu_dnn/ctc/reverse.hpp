// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "occupancy.hpp"

namespace aigpu::dnn::ctc {

namespace detail {

/// The saved alpha at each boundary predates the first frame of a
/// chunk. A unit stride reads the full tape directly. Larger strides
/// reconstruct only the rows needed before the current suffix.
class Replay {
public:
  explicit Replay(const Trace& trace)
      : trace_(trace) {}

  Replay(const Trace&&) = delete;

  Status restore(size_t chunk, size_t begin, size_t end) {
    first_ = trace_.checkpoint(chunk);
    for (size_t t = begin; t + 1 < end; ++t) {
      Normalizer normalizer;
      Status status = trace_.recover(t, normalizer);
      if (status != Status::ok) {
        return status;
      }
      auto prior = prefix(t - begin);
      auto result = prefix(t + 1 - begin);
      advance(trace_.target, prior, result, t, trace_.emission(t), normalizer);
    }
    return Status::ok;
  }

  Paths prefix(size_t offset) const {
    return offset ? trace_.rolling(offset - 1) : first_;
  }

private:
  const Trace& trace_;
  Paths first_{};
};

inline Status reverse(const Data& data, const Trace& trace, Metrics& metrics) {
  Path likelihood;
  Status status = trace.read(likelihood);
  if (status != Status::ok) {
    return status;
  }
  const auto& target = trace.target;
  const auto& c = data.model.config;
  if (data.model.has(AIGPU_CTC_D_BIAS)) {
    auto partials = trace.bias();
    for (size_t i = 0; i < partials.count; ++i) {
      partials.set(i, Path::unit());
    }
  }
  FrameGradient gradient(data, trace, metrics);
  size_t end = likelihood.reachable() ? target.frames : 0;
  status = gradient.padding(end);
  if (status != Status::ok || !end) {
    return status;
  }
  Paths suffix = trace.suffix(end % 2);
  suffix.clear();
  for (size_t s = target.finals(); s < target.states(); ++s) {
    suffix.set(s, Path::unit());
  }
  Replay replay(trace);
  Paths branches = trace.branches();
  while (end) {
    size_t chunk = (end - 1) / c.stride;
    size_t begin = chunk * c.stride;
    status = replay.restore(chunk, begin, end);
    if (status != Status::ok) {
      return status;
    }
    while (end > begin) {
      size_t t = --end;
      Normalizer norm;
      status = trace.recover(t, norm);
      if (status != Status::ok) {
        return status;
      }
      auto row = trace.emission(t);
      auto next = trace.suffix(t % 2);
      auto alpha = replay.prefix(t - begin);
      retreat(target, alpha, suffix, next, branches, t, row, norm);
      status = gradient.emit(t, row, norm, branches, likelihood);
      if (status != Status::ok) {
        return status;
      }
      suffix = next;
    }
  }
  return Status::ok;
}

struct Reverse {
  static bool required(const Model& model) {
    return model.reverse();
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(Posterior) + model.count(ScoreGradient);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Trace trace(data, b);
      Status status = trace.open();
      if (status == Status::ok) {
        status = reverse(data, trace, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Reverse = batch::Pass<Model, detail::Reverse>;

} // namespace aigpu::dnn::ctc

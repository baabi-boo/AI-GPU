// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "history.hpp"

namespace aigpu::dnn::pcen {

namespace detail {

/// Advance a single frame. Replays need only the recurrence, so they
/// skip the compressor and all writes to the staging area.
inline Status advance(const Record& item, size_t t, Row current, Metrics* metrics) {
  bool restart;
  auto status = item.restart(t, restart);
  if (status != Status::ok) {
    return status;
  }
  const auto& data = item.data;
  const auto& cfg = item.cfg;
  const float* source = item.references(t);
  const float* input = data.source(Input).data + item.signal(t, 0);
  bool prime = restart && item.model.has(AIGPU_PCEN_PRIME);
  Selection selected(source, cfg.channels, cfg.radius, item.slab(Candidates));
  for (size_t c = 0; c < cfg.channels; ++c) {
    if (input[c] < 0 || source[c] < 0) {
      return Status::invalid_argument;
    }
    Parameters p;
    status = Parameters::read(data, c, p);
    if (status != Status::ok) {
      return status;
    }
    Total prior = restart ? item.initial(c) : current.get(c);
    Total state = transition(prior, source[selected.next()], prime ? 1 : p.smoothing);
    if (!state.valid() || state.value() < 0) {
      return Status::overflow;
    }
    current.set(c, state);
    if (metrics) {
      Response response;
      status = response.evaluate(input[c], state, p);
      size_t index = item.signal(t, c);
      if (status == Status::ok) {
        status = data.write(Result, index, response.value, *metrics);
      }
      if (status == Status::ok && item.model.has(AIGPU_PCEN_TRACE)) {
        status = data.write(Trace, index, state.value(), *metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
  }
  return Status::ok;
}

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(Result) + model.count(Final) + model.count(Trace);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Record item(data, b);
      Status status = item.open();
      if (status == Status::ok) {
        status = process(item, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status process(const Record& item, Metrics& metrics) {
    auto current = item.row(Current);
    const auto& cfg = item.cfg;
    for (size_t c = 0; c < cfg.channels; ++c) {
      current.set(c, item.initial(c));
    }
    for (size_t t = 0; t < item.frames; ++t) {
      if (cfg.stride && t % cfg.stride == 0) {
        item.row(Checkpoints, t/cfg.stride).copy(current);
      }
      auto status = advance(item, t, current, &metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t c = 0; c < cfg.channels; ++c) {
      auto status = item.data.write(Final, item.state(c), current.get(c).value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    auto status = item.pad(Result, metrics);
    return status == Status::ok ? item.pad(Trace, metrics) : status;
  }
};

} // namespace detail

using Forward = batch::Pass<Model, detail::Forward>;

} // namespace aigpu::dnn::pcen

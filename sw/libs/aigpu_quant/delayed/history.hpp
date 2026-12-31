// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "recipe.hpp"

namespace aigpu::quant::delayed {

struct alignas(8) Decision {
  uint64_t step = 0;
  float local = 0;
  float observed = 0;
  float reference = 0;
  float used = 0;
  float next = 0;
  uint32_t reserved = 0;

  bool matches(const Decision& other) const {
    return step == other.step && local == other.local && observed == other.observed
        && reference == other.reference && used == other.used && next == other.next
        && !reserved && !other.reserved;
  }

  Status check(const Recipe& recipe, const State& previous) const {
    if (step != previous.steps || step == UINT64_MAX || reserved) {
      return Status::wrong_order;
    }
    if (!kernels::finite(local) || !kernels::finite(observed) || !kernels::finite(reference)
        || local < 0 || observed < local || reference < 0
        || !recipe.permits(used) || !recipe.permits(next)) {
      return Status::malformed;
    }
    auto config = recipe.config();
    if ((config.mode == AIGPU_Q_CURRENT && used != next)
        || (config.mode != AIGPU_Q_CURRENT && previous.scale && used != previous.scale)
        || (config.mode == AIGPU_Q_FIXED && used != next)
        || ((step + 1) % config.interval && used != next)) {
      return Status::wrong_order;
    }
    return Status::ok;
  }
};

inline Status check_state(const Recipe& recipe, State state) {
  if (!recipe.bounds().minimum) {
    return Status::wrong_order;
  }
  if (state.steps == UINT64_MAX) {
    return Status::overflow;
  }
  if (!kernels::finite(state.scale)) {
    return Status::nonfinite;
  }
  if (state.reserved || (state.scale && !recipe.permits(state.scale))
      || (!state.scale && (state.steps || recipe.config().mode == AIGPU_Q_FIXED))) {
    return Status::invalid_argument;
  }
  return Status::ok;
}

inline Status check_peaks(Span<const float> input, size_t count, float& peak) {
  if (count > observation_limit) {
    return Status::invalid_shape;
  }
  Status status = input.check(count);
  if (status != Status::ok) {
    return status;
  }
  float value = 0;
  for (size_t i = 0; i < count; ++i) {
    float x = input[i];
    if (!kernels::finite(x)) {
      return Status::nonfinite;
    }
    if (x < 0) {
      return Status::invalid_argument;
    }
    value = kernels::maximum(value, x);
  }
  peak = value;
  return Status::ok;
}

/// Preview a ring replacement. It is excluded from the committed state
/// until every payload and optional reconstruction has been produced.
class History {
public:
  static Status evaluate(const Recipe& recipe, State state, Span<const float> history,
                         Span<const float> peers, float local, Decision& result) {
    Status status = check_state(recipe, state);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::finite(local)) {
      return Status::nonfinite;
    }
    if (local < 0) {
      return Status::invalid_argument;
    }
    auto config = recipe.config();
    float remote;
    status = check_peaks(peers, config.peers, remote);
    if (status != Status::ok) {
      return status;
    }
    Decision decision;
    decision.step = state.steps;
    decision.local = local;
    decision.observed = kernels::maximum(local, remote);
    status = reference(config, state.steps, history, decision.observed, decision.reference);
    if (status != Status::ok) {
      return status;
    }
    if (config.mode == AIGPU_Q_CURRENT || !state.scale) {
      status = recipe.select(decision.observed, state.scale, decision.used);
      if (status != Status::ok) {
        return status;
      }
    } else {
      decision.used = state.scale;
    }
    decision.next = decision.used;
    if (config.mode != AIGPU_Q_FIXED && config.mode != AIGPU_Q_CURRENT
        && (state.steps + 1) % config.interval == 0) {
      status = recipe.select(decision.reference, decision.used, decision.next);
      if (status != Status::ok) {
        return status;
      }
    }
    status = decision.check(recipe, state);
    if (status == Status::ok) {
      result = decision;
    }
    return status;
  }

  /// Verify a candidate against the live step, peers and history. This
  /// catches repeated commits and stale ring slots on device readback.
  static Status verify(const Recipe& recipe, State state, Span<const float> history,
                       Span<const float> peers, const Decision& candidate) {
    Decision expected;
    Status status = evaluate(recipe, state, history, peers, candidate.local, expected);
    if (status != Status::ok) {
      return status;
    }
    return candidate.matches(expected) ? Status::ok : Status::wrong_order;
  }

  static Status commit(const Recipe& recipe, State& state, Span<float> history,
                       Span<const float> peers, Decision candidate) {
    Status status = verify(recipe, state, history.read_only(), peers, candidate);
    if (status != Status::ok) {
      return status;
    }
    auto count = recipe.config().history;
    Region updates = history.region(count);
    Region control{reinterpret_cast<uintptr_t>(&state), sizeof(state)};
    Region sources = peers.region(recipe.config().peers);
    if (updates.overlaps(control) || updates.overlaps(sources) || control.overlaps(sources)) {
      return Status::overlap;
    }
    history[state.steps % count] = candidate.observed;
    state = {state.steps + 1, candidate.next, 0};
    return Status::ok;
  }

private:
  static Status reference(const Configuration& config, uint64_t steps, Span<const float> history,
                          float observed, float& result) {
    Status status = history.check(config.history);
    if (status != Status::ok) {
      return status;
    }
    size_t replaced = steps % config.history;
    float maximum = 0;
    double squares = 0;
    double compensation = 0;
    for (size_t i = 0; i < config.history; ++i) {
      float value = history[i];
      if (!kernels::finite(value)) {
        return Status::nonfinite;
      }
      if (value < 0 || (i >= steps && value != 0)) {
        return Status::malformed;
      }
      if (i == replaced) {
        value = observed;
      }
      maximum = kernels::maximum(maximum, value);
      double adjusted = static_cast<double>(value) * value - compensation;
      double next = squares + adjusted;
      compensation = (next - squares) - adjusted;
      squares = next;
    }
    if (config.mode == AIGPU_Q_DELAYED_MAX) {
      result = maximum;
    } else if (config.mode == AIGPU_Q_DELAYED_RMS) {
      uint64_t entries = kernels::minimum<uint64_t>(config.history, steps + 1);
      double root = __builtin_sqrt(squares / static_cast<double>(entries));
      result = static_cast<float>(kernels::minimum<double>(maximum, root));
    } else {
      result = observed;
    }
    return Status::ok;
  }
};

static_assert(sizeof(Decision) == 32);

} // namespace aigpu::quant::delayed

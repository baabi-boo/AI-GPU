// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "parameters.hpp"

namespace aigpu::dnn::ssm {

namespace detail {

struct Readout {
  const Coefficient& coefficient;
  double upstream;
  Total sum;

  void operator()(const Data& data, const Channel& channel, size_t n, double state) {
    double projection = data.source(source(AIGPU_SSM_C))[channel.c(data.model, n)];
    sum.add(projection * state);
    coefficient.add(channel, n, upstream * state);
  }
};

struct Replay {
  void operator()(const Data&, const Channel&, size_t, double) const {}
};

/// Forward and checkpoint replay perform the exact same state updates.
/// Observing a state immediately makes a C-only gradient independent of
/// sequence length in workspace, including when C is shared over tokens.
template <typename Observer>
Status advance(const Data& data, const Token& token, const Channel& channel, Observer& observe) {
  const Model& m = data.model;
  History history = History::open(data, channel, token);
  if (!token.active) {
    for (size_t n = 0; n < m.config.states; ++n) {
      history.save(n, history.prior(n));
    }
    return Status::ok;
  }
  Step step;
  Status status = channel.duration(data, step);
  if (status != Status::ok) {
    return status;
  }
  double x = data.source(source(AIGPU_SSM_X))[channel.x];
  auto rates = data.source(source(AIGPU_SSM_A));
  auto input = data.source(source(AIGPU_SSM_B));
  for (size_t n = 0; n < m.config.states; ++n) {
    Transition transition;
    status = Transition::make(m, step, rates[channel.a(m, n)], transition);
    if (status != Status::ok) {
      return status;
    }
    double drive = x * input[channel.b(m, n)];
    double state = transition.apply(history.prior(n), drive);
    if (!__builtin_isfinite(state)) {
      return Status::overflow;
    }
    history.save(n, state);
    observe(data, channel, n, state);
  }
  return Status::ok;
}

inline Status replay(const Data& data, const Cohort& owner, Interval interval) {
  Replay observe;
  for (size_t time = interval.begin; time < interval.end; ++time) {
    Token token;
    Status status = Token::load(data, owner.sequence, time, token);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = owner.channels.begin; i < owner.channels.end; ++i) {
      Channel channel = Channel::at(data.model, owner, token, i);
      status = advance(data, token, channel, observe);
      if (status != Status::ok) {
        return status;
      }
    }
  }
  return Status::ok;
}

} // namespace detail

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.config.batches * Cohort::partitions(m, false);
  }

  static size_t elements(const Model& m) {
    size_t variable = m.dynamic_gradient(AIGPU_SSM_C) ? m.dynamic_count() : 0;
    return m.output_count() + m.count(Final) + variable + m.count(derivative(AIGPU_SSM_GATE));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    for (size_t task = range.begin; task < range.end; ++task) {
      Cohort owner = Cohort::decode(m, false, task);
      Coefficient coefficient(data, owner, AIGPU_SSM_C);
      auto skip = Accumulator::parameter(data, owner.sequence, AIGPU_SSM_SKIP);
      skip.reset(m.flag(AIGPU_SSM_HEAD_SKIP) ? owner.heads(m) : owner.channels, 1);
      for (size_t time = 0; time < m.config.tokens; ++time) {
        Token token;
        Status status = Token::load(data, owner.sequence, time, token);
        if (status != Status::ok) {
          return status;
        }
        coefficient.start();
        for (size_t i = owner.channels.begin; i < owner.channels.end; ++i) {
          Channel channel = Channel::at(m, owner, token, i);
          status = step(data, token, channel, coefficient, skip, metrics);
          if (status != Status::ok) {
            return status;
          }
        }
        status = coefficient.finish(data, token, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status step(const Data& data, const Token& token, const Channel& channel,
                     const Coefficient& coefficient, Accumulator skip, Metrics& metrics) {
    const auto& m = data.model;
    Modulation gate = channel.gate(data);
    double seed = token.active && m.config.gradients ? data.source(Upstream)[channel.x] : 0;
    detail::Readout readout{coefficient, seed * gate.value, {}};
    Status status = detail::advance(data, token, channel, readout);
    if (status != Status::ok) {
      return status;
    }
    if (token.active && m.has(AIGPU_SSM_SKIP)) {
      double x = data.source(source(AIGPU_SSM_X))[channel.x];
      readout.sum.add(x * channel.skip_value(data));
      if (skip.present()) {
        skip.add(channel.skip, x * readout.upstream);
      }
    }
    double y = readout.sum.value();
    status = data.write(Result, channel.x, y * gate.value, metrics);
    if (status == Status::ok && m.wants(AIGPU_SSM_GATE)) {
      status = data.write(derivative(AIGPU_SSM_GATE), channel.x, seed * y * gate.slope, metrics);
    }
    if (status == Status::ok && token.time + 1 == m.config.tokens && m.flag(AIGPU_SSM_FINAL)) {
      auto state = data.temporary(Tape);
      size_t row = m.slot(token.time) * m.state_count() + channel.state;
      for (size_t n = 0; n < m.config.states; ++n) {
        status = data.write(Final, channel.state + n, state[row + n], metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return status;
  }
};

using Scan = batch::Pass<Model, Forward>;

} // namespace aigpu::dnn::ssm

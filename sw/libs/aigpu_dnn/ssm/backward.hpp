// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::dnn::ssm {

/// One cohort owns all the channel contributions to its B and step
/// gradients. A reset cuts the path to the preceding time step, after
/// the current state's dependence on B, X and dt has been differentiated.
struct Backward {
  static bool required(const Model& m) {
    return m.reverse();
  }

  static size_t tasks(const Model& m) {
    return m.config.batches * Cohort::partitions(m, true);
  }

  static size_t elements(const Model& m) {
    size_t variable = m.dynamic_gradient(AIGPU_SSM_B) ? m.dynamic_count() : 0;
    return m.count(derivative(AIGPU_SSM_X)) + m.count(derivative(AIGPU_SSM_DELTA))
         + m.count(derivative(AIGPU_SSM_INITIAL)) + variable;
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t task = range.begin; task < range.end; ++task) {
      Cohort owner = Cohort::decode(data.model, true, task);
      Status status = sequence(data, owner, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  struct Parameters {
    Coefficient coefficient;
    Accumulator rate;
    Accumulator bias;

    Parameters(const Data& data, const Cohort& owner)
        : coefficient(data, owner, AIGPU_SSM_B),
          rate(Accumulator::parameter(data, owner.sequence, AIGPU_SSM_A)),
          bias(Accumulator::parameter(data, owner.sequence, AIGPU_SSM_BIAS)) {
      Interval heads = owner.heads(data.model);
      rate.reset(heads, data.model.a_width());
      bias.reset(heads, 1);
    }
  };

  static Status sequence(const Data& data, const Cohort& owner, Metrics& metrics) {
    const Model& m = data.model;
    Parameters parameters(data, owner);
    const auto& c = m.config;
    auto carry = data.temporary(Carry);
    auto terminal = data.source(FinalUpstream);
    size_t sequence = owner.sequence * c.channels;
    size_t begin = (sequence + owner.channels.begin) * c.states;
    size_t end = (sequence + owner.channels.end) * c.states;
    for (size_t i = begin; i < end; ++i) {
      carry[i] = terminal.empty() ? 0 : terminal[i];
    }
    // The final window was written last during the forward traversal.
    // For earlier windows recover all states except the stored boundary.
    size_t stop = c.tokens;
    while (stop) {
      size_t start = c.checkpoint ? ((stop - 1) / c.checkpoint) * c.checkpoint : 0;
      if (stop < c.tokens) {
        Status status = detail::replay(data, owner, {start, stop - 1});
        if (status != Status::ok) {
          return status;
        }
      }
      for (size_t index = stop; index > start; --index) {
        Token token;
        Status status = Token::load(data, owner.sequence, index - 1, token);
        if (status == Status::ok) {
          status = visit(data, owner, token, parameters, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      stop = start;
    }
    if (m.wants(AIGPU_SSM_INITIAL)) {
      for (size_t i = begin; i < end; ++i) {
        Status status = data.write(derivative(AIGPU_SSM_INITIAL), i, carry[i], metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  static Status visit(const Data& data, const Cohort& owner, const Token& token,
                      const Parameters& parameters, Metrics& metrics) {
    const Model& m = data.model;
    parameters.coefficient.start();
    size_t i = owner.channels.begin;
    while (i < owner.channels.end) {
      Channel first = Channel::at(m, owner, token, i);
      Step step;
      if (token.active) {
        Status status = first.duration(data, step);
        if (status != Status::ok) {
          return status;
        }
      }
      Total duration;
      size_t end = kernels::minimum(owner.channels.end, (first.head + 1) * m.channels_per_head());
      for (; i < end; ++i) {
        Channel channel = Channel::at(m, owner, token, i);
        Total dx;
        if (token.active) {
          Status status = pullback(data, token, channel, parameters, step, dx, duration);
          if (status != Status::ok) {
            return status;
          }
        }
        if (m.wants(AIGPU_SSM_X)) {
          Status status = data.write(derivative(AIGPU_SSM_X), channel.x, dx.value(), metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      if (m.step_gradient()) {
        double result = duration.value();
        if (parameters.bias.present()) {
          parameters.bias.add(first.head, result);
        }
        if (m.wants(AIGPU_SSM_DELTA)) {
          Status status = data.write(derivative(AIGPU_SSM_DELTA), first.step, result, metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return parameters.coefficient.finish(data, token, metrics);
  }

  static Status pullback(const Data& data, const Token& token, const Channel& channel,
                         const Parameters& parameters, Step step, Total& dx, Total& duration) {
    const Model& m = data.model;
    double dy = double(data.source(Upstream)[channel.x]) * channel.gate(data).value;
    double x = data.source(source(AIGPU_SSM_X))[channel.x];
    auto rates = data.source(source(AIGPU_SSM_A));
    auto input = data.source(source(AIGPU_SSM_B));
    auto output = data.source(source(AIGPU_SSM_C));
    auto carry = data.temporary(Carry);
    History history = History::open(data, channel, token);
    dx.add(dy * channel.skip_value(data));
    for (size_t n = 0; n < m.config.states; ++n) {
      size_t index = channel.state + n;
      size_t rate = channel.a(m, n);
      double b = input[channel.b(m, n)];
      double grad = carry[index] + dy * output[channel.c(m, n)];
      Transition transition;
      Status status = Transition::make(m, step, rates[rate], transition);
      if (status != Status::ok) {
        return status;
      }
      if (!__builtin_isfinite(grad)) {
        return Status::overflow;
      }
      if (m.wants(AIGPU_SSM_X)) {
        dx.add(grad * transition.scale * b);
      }
      if (m.wants(AIGPU_SSM_B)) {
        parameters.coefficient.add(channel, n, grad * transition.scale * x);
      }
      if (m.saved()) {
        double prior = history.prior(n);
        double drive = b * x;
        if (parameters.rate.present()) {
          parameters.rate.add(rate, grad * transition.parameter_slope(prior, drive));
        }
        if (m.step_gradient()) {
          duration.add(grad * transition.duration_slope(prior, drive));
        }
      }
      carry[index] = token.reset ? 0 : transition.decay * grad;
    }
    return Status::ok;
  }
};

using Adjoint = batch::Pass<Model, Backward>;

} // namespace aigpu::dnn::ssm

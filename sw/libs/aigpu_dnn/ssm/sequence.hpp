// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "transition.hpp"

namespace aigpu::dnn::ssm {

/// Share a task only across channels that reduce to a common destination.
/// The forward and reverse grids can use different partitions because
/// all carries and saved states are indexed by channel, independent of
/// which task produced them.
struct Cohort {
  size_t sequence = 0;
  size_t group = 0;
  Interval channels{};

  static size_t partitions(const Model& m, bool reverse) {
    if (m.dynamic_gradient(reverse ? AIGPU_SSM_B : AIGPU_SSM_C)) {
      return m.config.groups;
    }
    if (reverse ? m.saved() : (m.wants(AIGPU_SSM_SKIP) && m.flag(AIGPU_SSM_HEAD_SKIP))) {
      return m.config.heads;
    }
    return m.config.channels;
  }

  static Cohort decode(const Model& m, bool reverse, size_t task) {
    size_t parts = partitions(m, reverse);
    size_t width = m.config.channels / parts;
    size_t begin = (task % parts) * width;
    return {task / parts, begin / (m.config.channels / m.config.groups), {begin, begin + width}};
  }

  Interval heads(const Model& m) const {
    size_t width = m.channels_per_head();
    return {channels.begin / width, (channels.end - 1) / width + 1};
  }
};

struct Token {
  size_t time = 0;
  size_t row = 0;
  bool active = false;
  bool reset = false;

  static Status load(const Data& data, size_t sequence, size_t step, Token& result) {
    if (sequence >= data.model.config.batches || step >= data.model.config.tokens) {
      return Status::invalid_argument;
    }
    size_t row = sequence * data.model.config.tokens + step;
    Token token{step, row};
    Status status = data.enabled(Enabled, row, token.active);
    if (status == Status::ok && data.model.flag(AIGPU_SSM_RESET)) {
      status = data.enabled(Reset, row, token.reset);
    }
    if (status == Status::ok) {
      token.reset &= token.active;
      result = token;
    }
    return status;
  }
};

struct Channel {
  size_t head = 0;
  size_t column = 0;
  size_t state = 0;
  size_t x = 0;
  size_t step = 0;
  size_t skip = 0;
  size_t dynamic = 0;

  static Channel at(const Model& m, const Cohort& owner, const Token& token, size_t index) {
    const Config& c = m.config;
    size_t head = index / m.channels_per_head();
    size_t dynamic = m.flag(AIGPU_SSM_FIXED_B) && m.flag(AIGPU_SSM_FIXED_C)
                   ? 0 : (token.row * c.groups + owner.group) * c.states;
    return {head, index * c.states, (owner.sequence * c.channels + index) * c.states,
            token.row * c.channels + index, token.row * c.heads + head,
            m.flag(AIGPU_SSM_HEAD_SKIP) ? head : index, dynamic};
  }

  size_t a(const Model& m, size_t n) const {
    return m.flag(AIGPU_SSM_SCALAR_A) ? head : head * m.config.states + n;
  }

  size_t b(const Model& m, size_t n) const {
    return (m.flag(AIGPU_SSM_FIXED_B) ? column : dynamic) + n;
  }

  size_t c(const Model& m, size_t n) const {
    return (m.flag(AIGPU_SSM_FIXED_C) ? column : dynamic) + n;
  }

  Status duration(const Data& data, Step& result) const {
    double raw = data.source(source(AIGPU_SSM_DELTA))[step];
    if (data.model.has(AIGPU_SSM_BIAS)) {
      raw += data.source(source(AIGPU_SSM_BIAS))[head];
    }
    return Step::decode(data.model, raw, result);
  }

  Modulation gate(const Data& data) const {
    return data.model.has(AIGPU_SSM_GATE)
         ? Modulation::silu(data.source(source(AIGPU_SSM_GATE))[x]) : Modulation{};
  }

  double skip_value(const Data& data) const {
    return data.model.has(AIGPU_SSM_SKIP) ? data.source(source(AIGPU_SSM_SKIP))[skip] : 0;
  }
};

/// Channels have a contiguous state vector at each saved row. A one-row
/// tape is updated in place because independent states never read one
/// another. The prior of a disabled token is carried through unchanged.
struct History {
  Span<double> tape;
  Span<const float> initial;
  size_t start = 0;
  size_t previous = 0;
  size_t current = 0;
  bool reset = false;
  bool first = false;

  static History open(const Data& data, const Channel& channel, const Token& token) {
    const auto& m = data.model;
    size_t stride = m.state_count();
    size_t offset = channel.state;
    size_t current = offset + stride * m.slot(token.time);
    size_t previous = token.time ? offset + stride * m.slot(token.time - 1) : 0;
    return {data.temporary(Tape), data.source(source(AIGPU_SSM_INITIAL)), offset,
            previous, current, token.reset, !token.time};
  }

  double prior(size_t n) const {
    if (reset) {
      return 0;
    }
    if (first) {
      return initial.empty() ? 0 : initial[start + n];
    }
    return tape[previous + n];
  }

  void save(size_t n, double value) const {
    tape[current + n] = value;
  }
};

} // namespace aigpu::dnn::ssm

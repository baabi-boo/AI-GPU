// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "column.hpp"

namespace aigpu::dnn::delta {
namespace detail {

/// A grouped query/key derivative collects all repeated heads on
/// one lane. When neither is requested, independent heads can run
/// in parallel even if they read the same query/key features.
struct Owner {
  size_t batch;
  size_t group;
  Interval heads;

  static size_t width(const Model& m) {
    return m.shared() ? m.config.groups : m.config.heads;
  }

  static Owner at(const Model& m, size_t task) {
    size_t count = width(m);
    size_t n = m.shared() ? m.fanout() : 1;
    size_t begin = task % count * n;
    return {task / count, begin / m.fanout(), {begin, begin + n}};
  }

  void initialize(const Data& data) const {
    const Model& m = data.model;
    const auto& c = m.config;
    auto terminal = data.source(Model::FinalUpstream);
    for (size_t h = heads.begin; h < heads.end; ++h) {
      size_t owner = batch * c.heads + h;
      Decay::at(data, owner).reset();
      if (m.recurrent()) {
        size_t n = size_t(c.keys) * c.values;
        Accumulators carry(data.temporary(Carry), n * owner);
        for (size_t i = 0; i < n; ++i) {
          double seed = terminal.data ? terminal[owner * n + i] : 0;
          carry.write(i, {seed, 0});
        }
      }
    }
  }

  Status initial(const Data& data, Metrics& metrics) const {
    if (!data.model.wants(AIGPU_DELTA_INITIAL)) {
      return Status::ok;
    }
    const auto& c = data.model.config;
    size_t stride = size_t(c.keys) * c.values;
    Accumulators carry(data.temporary(Carry), 0);
    for (size_t h = heads.begin; h < heads.end; ++h) {
      size_t start = (batch * c.heads + h) * stride;
      for (size_t i = start; i < start + stride; ++i) {
        Status status = data.write(Model::derivative(AIGPU_DELTA_INITIAL), i,
                                   carry.read(i).value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  /// Window terminals were saved in the forward pass. Replay the
  /// preceding states, starting at the prior terminal or initial.
  Status replay(const Data& data, Interval window) const {
    if (!data.model.config.checkpoint) {
      return Status::ok;
    }
    for (size_t i = window.begin; i + 1 < window.end; ++i) {
      Token token;
      Status status = Token::load(data, batch, i, token);
      if (status != Status::ok) {
        return status;
      }
      for (size_t h = heads.begin; h < heads.end; ++h) {
        Step step = Step::at(data, token, h);
        for (size_t j = 0; j < data.model.config.values; ++j) {
          status = advance(data, step, j, nullptr);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }

  Status visit(const Data& data, size_t time, Metrics& metrics) const {
    const auto& m = data.model;
    Token token;
    Status status = Token::load(data, batch, time, token);
    if (status != Status::ok) {
      return status;
    }
    Features features(data, batch, group);
    features.clear(m.config.keys);
    for (size_t h = heads.begin; h < heads.end; ++h) {
      Step step = Step::at(data, token, h);
      auto decay = Decay::at(data, step.sequence_head);
      decay.bucket.clear(m.decays());
      Total beta;
      for (size_t j = 0; j < m.config.values; ++j) {
        Column column(data, step, j);
        status = column.backward(features, decay, beta, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      status = decay.emit(data, step, metrics);
      if (status == Status::ok && m.wants(AIGPU_DELTA_BETA)) {
        status = data.write(Model::derivative(AIGPU_DELTA_BETA), step.sample,
                            beta.value() * step.beta.slope, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return features.publish(data, token.row * m.config.groups + group, metrics);
  }
};

struct Backward {
  static bool required(const Model& m) {
    return m.reverse();
  }

  static size_t tasks(const Model& m) {
    return m.config.batches * Owner::width(m);
  }

  static size_t elements(const Model& m) {
    size_t sum = 0;
    for (size_t i = 0; i <= AIGPU_DELTA_INITIAL; ++i) {
      if (i != AIGPU_DELTA_GATE) {
        sum += m.count(Model::derivative(i));
      }
    }
    return sum;
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    for (size_t task = range.begin; task < range.end; ++task) {
      auto owner = Owner::at(m, task);
      owner.initialize(data);
      for (size_t cursor = m.windows(); cursor > 0; --cursor) {
        Interval interval = m.window(cursor - 1);
        Status status = owner.replay(data, interval);
        if (status != Status::ok) {
          return status;
        }
        for (size_t t = interval.end; t > interval.begin; --t) {
          status = owner.visit(data, t - 1, metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      Status status = owner.initial(data, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Pullback = batch::Pass<Model, detail::Backward>;

} // namespace aigpu::dnn::delta

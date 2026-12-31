// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "history.hpp"

namespace aigpu::dnn::delta {
namespace detail {

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.heads() * m.config.values;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::Result) + m.count(Model::Final)
         + m.count(Model::derivative(AIGPU_DELTA_GATE));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& c = data.model.config;
    for (size_t task = range.begin; task < range.end; ++task) {
      size_t value = task % c.values;
      size_t head = (task / c.values) % c.heads;
      size_t batch = task / c.values / c.heads;
      for (size_t t = 0; t < c.tokens; ++t) {
        Token token;
        Status status = Token::load(data, batch, t, token);
        if (status != Status::ok) {
          return status;
        }
        Step step = Step::at(data, token, head);
        Total readout;
        status = advance(data, step, value, &readout);
        if (status == Status::ok) {
          status = emit(data, step, value, readout, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status emit(const Data& data, const Step& step, size_t value, Total readout,
                     Metrics& metrics) {
    const Model& m = data.model;
    const auto& c = m.config;
    size_t index = step.values + value;
    double branch = readout.value() * c.scale;
    Gate gate = Gate::at(data, index);
    Status status = data.write(Model::Result, index, branch * gate.value, metrics);
    if (status == Status::ok && m.wants(AIGPU_DELTA_GATE)) {
      double dy = data.source(Model::Upstream)[index];
      status = data.write(Model::derivative(AIGPU_DELTA_GATE), index,
                          branch * (dy * gate.slope), metrics);
    }
    if (status != Status::ok || step.token.time + 1 != c.tokens || !m.flag(AIGPU_DELTA_FINAL)) {
      return status;
    }
    History history = History::open(data, step, value);
    for (size_t i = 0; i < c.keys; ++i) {
      status = data.write(Model::Final, step.address + i * c.values + value,
                          history.current(i), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Scan = batch::Pass<Model, detail::Forward>;

} // namespace aigpu::dnn::delta

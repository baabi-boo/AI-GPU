// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "response.hpp"

namespace aigpu::dnn::causal {

struct Prepare {
  static bool required(const Model& m) {
    return m.cache();
  }

  static size_t tasks(const Model& m) {
    return m.input_count();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    auto drive = data.temporary(Drive);
    size_t width = data.model.config.input;
    for (size_t i = range.begin; i < range.end; ++i) {
      bool active;
      Status status = data.enabled(Model::Enabled, i / width, active);
      if (status == Status::ok) {
        drive[i] = 0;
        if (active) {
          status = detail::drive(data, i, drive[i]);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Forward outputs and the outgoing history have independent owners.
/// History includes the gated values in contiguous oldest-first order
/// so a later call can choose any width with the same history length.
struct Evaluate {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.output_count() + m.count(Model::Final);
  }

  static size_t elements(const Model& m) {
    return tasks(m) + m.count(Model::derivative(AIGPU_CAUSAL_GATE))
                    + m.count(Model::derivative(AIGPU_CAUSAL_RESIDUAL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    size_t split = data.model.output_count();
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status = i < split ? output(data, i, metrics) : history(data, i - split, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status output(const Data& data, size_t index, Metrics& metrics) {
    const auto& c = data.model.config;
    size_t row = index / c.output;
    Timeline axis;
    Status status = Timeline::open(data, row / c.tokens, axis);
    Point token;
    if (status == Status::ok) {
      status = axis.locate(row % c.tokens, token);
    }
    ActivationPair pair;
    if (status == Status::ok && token.active) {
      status = detail::convolve(data, axis, token, index % c.output, pair);
    }
    return status == Status::ok ? detail::publish(data, index, pair, token.active, metrics) : status;
  }

  static Status history(const Data& data, size_t index, Metrics& metrics) {
    const Model& m = data.model;
    size_t series = index / m.history();
    size_t column = series % m.config.input;
    Timeline axis;
    Status status = Timeline::open(data, series / m.config.input, axis);
    size_t floor;
    if (status == Status::ok) {
      status = axis.final_boundary(floor);
    }
    double value;
    if (status == Status::ok) {
      size_t position = axis.length() + index % m.history();
      status = detail::sample(data, axis, column, position, floor, value);
    }
    return status == Status::ok ? data.write(Model::Final, index, value, metrics) : status;
  }
};

using Precompute = batch::Pass<Model, Prepare>;
using Forward = batch::Pass<Model, Evaluate>;

} // namespace aigpu::dnn::causal

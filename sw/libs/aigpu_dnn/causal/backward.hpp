// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "response.hpp"

namespace aigpu::dnn::causal {

/// A source at logical position p contributes to outputs at
/// p + k * dilation, using tap W-1-k in the forward weight. Gather
/// this transpose by source to avoid conflicting scatter additions.
struct Transpose {
  static bool required(const Model& m) {
    return m.reverse();
  }

  static size_t tasks(const Model& m) {
    return (m.input_gradient() ? m.input_count() : 0) + m.count(Model::derivative(AIGPU_CAUSAL_INITIAL));
  }

  static size_t elements(const Model& m) {
    return m.count(Model::derivative(AIGPU_CAUSAL_X))
         + m.count(Model::derivative(AIGPU_CAUSAL_INPUT_GATE))
         + m.count(Model::derivative(AIGPU_CAUSAL_INITIAL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    size_t split = data.model.input_gradient() ? data.model.input_count() : 0;
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status = i < split ? input(data, i, metrics) : initial(data, i - split, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status input(const Data& data, size_t i, Metrics& metrics) {
    const auto& m = data.model;
    size_t row = i / m.config.input;
    Timeline axis;
    Status status = Timeline::open(data, row / m.config.tokens, axis);
    Point token;
    if (status == Status::ok) {
      status = axis.locate(row % m.config.tokens, token);
    }
    if (status != Status::ok) {
      return status;
    }
    Total total;
    ActivationPair gate;
    if (token.active) {
      status = gather(data, axis, i % m.config.input, token.position, total);
      if (status == Status::ok) {
        status = detail::input_gate(data, i, gate);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    if (m.wants(AIGPU_CAUSAL_X)) {
      double gradient = total.value() * gate.value;
      status = data.write(Model::derivative(AIGPU_CAUSAL_X), i, gradient, metrics);
    }
    if (status == Status::ok && m.wants(AIGPU_CAUSAL_INPUT_GATE)) {
      double x = data.source(Model::source(AIGPU_CAUSAL_X))[i];
      double gradient = total.value() * x * gate.slope;
      status = data.write(Model::derivative(AIGPU_CAUSAL_INPUT_GATE), i, gradient, metrics);
    }
    return status;
  }

  static Status initial(const Data& data, size_t i, Metrics& metrics) {
    const Model& m = data.model;
    size_t series = i / m.history();
    Timeline axis;
    Status status = Timeline::open(data, series / m.config.input, axis);
    Total total;
    if (status == Status::ok) {
      status = gather(data, axis, series % m.config.input, i % m.history(), total);
    }
    return status == Status::ok
         ? data.write(Model::derivative(AIGPU_CAUSAL_INITIAL), i, total.value(), metrics) : status;
  }

  static Status gather(const Data& data, const Timeline& axis, size_t channel,
                       size_t position, Total& total) {
    const auto& m = data.model;
    const auto& c = m.config;
    auto final = data.source(Model::FinalUpstream);
    if (final.data && position >= axis.length()) {
      size_t boundary;
      Status status = axis.final_boundary(boundary);
      if (status != Status::ok) {
        return status;
      }
      if (position >= boundary) {
        size_t row = (axis.sequence() * c.input + channel) * m.history();
        total.add(final[row + (position - axis.length())]);
      }
    }
    auto filter = data.source(Model::source(AIGPU_CAUSAL_FILTER));
    auto delta = data.temporary(Delta);
    size_t group = channel / m.in_group();
    size_t offset = channel % m.in_group();
    size_t first = position < m.history() ? kernels::ceil_div(m.history() - position, c.dilation) : 0;
    size_t last = kernels::minimum<size_t>(c.width, kernels::ceil_div(axis.stop() - position, c.dilation));
    for (size_t lag = first; lag < last; ++lag) {
      size_t logical = position + lag * c.dilation;
      size_t boundary;
      Status status = axis.boundary(logical - m.history(), boundary);
      if (status != Status::ok) {
        return status;
      }
      if (position < boundary) {
        break;
      }
      size_t row;
      status = axis.physical(logical, row);
      if (status != Status::ok) {
        return status;
      }
      for (size_t lane = 0; lane < m.out_group(); ++lane) {
        size_t out = group * m.out_group() + lane;
        size_t weight = (out * m.in_group() + offset) * c.width + (c.width - 1 - lag);
        ffn::multiply(total, delta[row * c.output + out], filter[weight]);
      }
    }
    return total.valid() ? Status::ok : Status::overflow;
  }
};

/// Every parameter owns its reduction over all sequences. Mask gaps
/// and segment boundaries use the same logical positions as the
/// forward pass. Bias derivatives need no filter or history reads.
struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_CAUSAL_FILTER))
         + m.count(Model::derivative(AIGPU_CAUSAL_BIAS));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const Model& m = data.model;
    size_t split = m.count(Model::derivative(AIGPU_CAUSAL_FILTER));
    for (size_t i = range.begin; i < range.end; ++i) {
      Total sum;
      bool filter = i < split;
      size_t index = filter ? i : i - split;
      Status status;
      if (filter) {
        status = weight(data, index, sum);
      } else {
        status = bias(data, index, sum);
      }
      if (status == Status::ok) {
        size_t operand = filter ? AIGPU_CAUSAL_FILTER : AIGPU_CAUSAL_BIAS;
        status = data.write(Model::derivative(operand), index, sum.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status weight(const Data& data, size_t i, Total& sum) {
    const auto& m = data.model;
    const auto& c = m.config;
    size_t output = (i / c.width) / m.in_group();
    size_t group = output / m.out_group();
    size_t channel = group * m.in_group() + (i / c.width) % m.in_group();
    size_t lag = m.history() - (i % c.width) * c.dilation;
    auto delta = data.temporary(Delta);
    for (size_t b = 0; b < c.batches; ++b) {
      Timeline axis;
      Status status = Timeline::open(data, b, axis);
      if (status != Status::ok) {
        return status;
      }
      for (size_t r = 0; r < axis.length(); ++r) {
        size_t logical = m.history() + r;
        size_t row;
        size_t floor;
        status = axis.physical(logical, row);
        if (status == Status::ok) {
          status = axis.boundary(r, floor);
        }
        double x;
        if (status == Status::ok) {
          status = detail::sample(data, axis, channel, logical - lag, floor, x);
        }
        if (status != Status::ok) {
          return status;
        }
        ffn::multiply(sum, x, delta[row * c.output + output]);
      }
    }
    return sum.valid() ? Status::ok : Status::overflow;
  }

  static Status bias(const Data& data, size_t output, Total& sum) {
    auto delta = data.temporary(Delta);
    for (size_t row = 0; row < data.model.rows(); ++row) {
      sum.add(delta[row * data.model.config.output + output]);
    }
    return sum.valid() ? Status::ok : Status::overflow;
  }
};

using InputGradient = batch::Pass<Model, Transpose>;
using FilterGradient = batch::Pass<Model, Parameters>;

} // namespace aigpu::dnn::causal

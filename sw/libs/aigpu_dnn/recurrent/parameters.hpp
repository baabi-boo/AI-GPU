// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "backward.hpp"
#include "forward.hpp"

namespace aigpu::dnn::recurrent::detail {

/// An individual parameter owns its entire time reduction. Weights
/// share one bank across batches. Locked gains instead have a bank
/// per stream and are reduced across enabled tokens in that stream.
struct Parameter {
  size_t operand = 0;
  size_t index = 0;
  size_t column = 0;
  size_t feature = 0;
  Interval streams{};

  static size_t span(const Model& m, size_t operand) {
    if (operand == AIGPU_RECURRENT_INITIAL || operand == AIGPU_RECURRENT_X) {
      return 0;
    }
    return m.wants(operand) ? m.operand_count(operand) : 0;
  }

  static Status select(const Model& m, size_t ordinal, Parameter& result) {
    for (size_t operand = 0; operand < Model::operands; ++operand) {
      size_t count = span(m, operand);
      if (ordinal < count) {
        bool locked = operand == AIGPU_RECURRENT_X_SCALE || operand == AIGPU_RECURRENT_H_SCALE;
        size_t units = locked ? 1 : m.config.batches;
        size_t block = count / (locked ? m.streams() : m.directions());
        size_t bank = ordinal / block;
        size_t local = ordinal % block;
        size_t stride = width(m, operand);
        result = {operand, ordinal, local % stride, local / stride,
                  {bank * units, (bank + 1) * units}};
        return Status::ok;
      }
      ordinal -= count;
    }
    return Status::invalid_argument;
  }

  static size_t width(const Model& m, size_t operand) {
    switch (operand) {
    case AIGPU_RECURRENT_WI:
    case AIGPU_RECURRENT_X_SCALE:
      return m.config.input;
    case AIGPU_RECURRENT_WH:
    case AIGPU_RECURRENT_H_SCALE:
      return m.output_width();
    case AIGPU_RECURRENT_PEEPHOLE:
    case AIGPU_RECURRENT_WP:
      return m.config.hidden;
    default:
      return 1;
    }
  }

  void add(const Stream& stream, const Point& point, Total& sum) const {
    const Model& m = stream.model();
    size_t step = point.step;
    auto slopes = Slopes::bind(stream, point);
    switch (operand) {
    case AIGPU_RECURRENT_WI: {
      const float* scale = stream.x_scale();
      double input = stream.input(point)[column] * (scale ? double(scale[column]) : 1);
      ffn::multiply(sum, slopes.values[feature], input);
      break;
    }
    case AIGPU_RECURRENT_WH: {
      const float* scale = stream.h_scale();
      double h = stream.previous(point).hidden(column) * (scale ? double(scale[column]) : 1);
      ffn::multiply(sum, slopes.coefficient(m, feature, column), h);
      break;
    }
    case AIGPU_RECURRENT_BI:
      sum.add(slopes.values[feature]);
      break;
    case AIGPU_RECURRENT_BH:
      sum.add(slopes.recurrent(feature));
      break;
    case AIGPU_RECURRENT_PEEPHOLE: {
      bool output = feature == m.gate_count() - 2;
      double c = output ? stream.state(step + 1)[m.output_width() + column]
                        : stream.previous(point).cell(column);
      size_t gate = output ? feature + 1 : feature;
      ffn::multiply(sum, slopes.gate(gate, column), c);
      break;
    }
    case AIGPU_RECURRENT_WP:
      ffn::multiply(sum, stream.projection(step)[feature], stream.features(step)[column]);
      break;
    case AIGPU_RECURRENT_BP:
      sum.add(stream.projection(step)[feature]);
      break;
    case AIGPU_RECURRENT_X_SCALE:
      Column::add(sum, stream, point, column, true);
      break;
    case AIGPU_RECURRENT_H_SCALE:
      sum.add(stream.scale_slopes(step)[column]);
      break;
    }
  }

  Status write(const Data& data, Metrics& metrics) const {
    Total sum;
    for (size_t i = streams.begin; i < streams.end; ++i) {
      Stream stream(data, i);
      for (size_t t = 0; t < data.model.config.tokens; ++t) {
        Point p;
        Status status = stream.visit(t, p);
        if (status != Status::ok) {
          return status;
        }
        if (p.enabled) {
          add(stream, p, sum);
        }
      }
    }
    return data.write(Model::derivative(operand), index, sum.value(), metrics);
  }
};

struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    size_t count = 0;
    for (size_t i = 0; i < Model::operands; ++i) {
      count += Parameter::span(m, i);
    }
    return count;
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t i = range.begin; i < range.end; ++i) {
      Parameter parameter;
      Status status = Parameter::select(data.model, i, parameter);
      if (status == Status::ok) {
        status = parameter.write(data, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::recurrent::detail

namespace aigpu::dnn::recurrent {

using Forward = batch::Pass<Model, detail::Forward>;
using Reverse = batch::Pass<Model, detail::Reverse>;
using Inputs = batch::Pass<Model, detail::Inputs>;
using Parameters = batch::Pass<Model, detail::Parameters>;

} // namespace aigpu::dnn::recurrent

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cells.hpp"

namespace aigpu::dnn::recurrent::detail {

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.streams();
  }

  static size_t elements(const Model& m) {
    return m.count(Model::Result) + m.count(Model::Final);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t lane = range.begin; lane < range.end; ++lane) {
      Stream stream(data, lane);
      Status status = scan(data, stream, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status scan(const Data& data, const Stream& stream, Metrics& metrics) {
    const Model& m = data.model;
    auto w = Weights::bind(stream);
    initialize(stream.state(0), stream.initial(), m.state());
    for (size_t t = 0; t < m.config.tokens; ++t) {
      Point p;
      Status status = stream.visit(t, p);
      if (status != Status::ok) {
        return status;
      }
      double* output = stream.state(t + 1);
      if (p.enabled) {
        status = Affine::evaluate(stream, w, p);
        if (status == Status::ok) {
          status = Transition::next(stream, w, p);
        }
        if (status != Status::ok) {
          return status;
        }
      } else {
        initialize(output, stream.state(t), m.state());
      }
      status = publish(data, Model::Result, stream.output(p), p.enabled ? output : nullptr,
                       m.output_width(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    if (m.flag(AIGPU_RECURRENT_FINAL)) {
      return publish(data, Model::Final, stream.index() * m.state(), stream.state(m.config.tokens),
                     m.state(), metrics);
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::recurrent::detail

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "sequence.hpp"

namespace aigpu::dnn::mel {

namespace detail {

struct Process {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(Result) + model.count(DInput);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Status status = Sequence(data, b, metrics).run();
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// A learnable filter may have a zero coefficient with a nonzero
/// derivative. Traverse the dense filter, including all such entries.
struct FilterGradient {
  static bool required(const Model& model) {
    return model.has(AIGPU_MEL_D_FILTER);
  }

  static size_t tasks(const Model& model) {
    return model.count(DFilter);
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto powers = data.temporary(SavedPower);
    auto derivatives = data.temporary(Adjoint);
    const Config& c = data.model.config;
    size_t bins = data.model.bins();
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t band = i / bins;
      size_t frequency = i % bins;
      Total sum;
      for (size_t b = 0; b < c.batches; ++b) {
        size_t frames;
        Status status = length(data, b, frames);
        if (status != Status::ok) {
          return status;
        }
        for (size_t t = 0; t < frames; ++t) {
          size_t row = b*c.frames+t;
          double x = powers[row*bins+frequency];
          double dy = derivatives[row*c.bands+band];
          double term = x * dy;
          sum.add(term);
          sum.add(fma(x, dy, -term));
        }
      }
      Status status = data.write(DFilter, i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Process = batch::Pass<Model, detail::Process>;
using FilterGradient = batch::Pass<Model, detail::FilterGradient>;

} // namespace aigpu::dnn::mel

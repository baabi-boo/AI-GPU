// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "analysis.hpp"
#include "synthesis.hpp"

namespace aigpu::dnn::stft {

namespace detail {

struct Process {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.output() + model.count(DInput) + model.count(Envelope);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Record record(data, b, metrics);
      Status status = record.open();
      if (status == Status::ok) {
        status = data.model.inverse() ? Synthesis(record).run() : Analysis(record).run();
      }
      if (status == Status::ok) {
        status = record.publish_energy();
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Reduce {
  static bool required(const Model& model) {
    return model.has(AIGPU_STFT_D_WINDOW);
  }

  static size_t tasks(const Model& model) {
    return model.config.window;
  }

  static size_t elements(const Model& model) {
    return model.count(DWindow);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto partials = data.temporary(WindowPartials);
    auto width = data.model.config.window;
    for (size_t i = range.begin; i < range.end; ++i) {
      Total sum;
      for (size_t b = 0; b < data.model.config.batches; ++b) {
        Accumulator record{partials.data + 2*b*width, width};
        sum.merge(record.total(i));
      }
      Status status = data.write(DWindow, i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Process = batch::Pass<Model, detail::Process>;
using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::stft

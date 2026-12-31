// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::ffn {

struct Expand {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.hidden_count();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    auto hidden = data.temporary(Hidden);
    auto gate = data.temporary(GateTape);
    auto up = data.temporary(UpTape);
    bool checkpoint = data.model.control(AIGPU_FFN_CHECKPOINT);
    for (size_t i = range.begin; i < range.end; ++i) {
      Product value;
      Status status = detail::project(data, i, value);
      if (status != Status::ok) {
        return status;
      }
      hidden[i] = value.value;
      if (!checkpoint) {
        if (gate.data) {
          gate[i] = value.gate;
        }
        if (up.data) {
          up[i] = value.up;
        }
      }
    }
    return Status::ok;
  }
};

/// Keep projection, per-channel scaling and residual accumulation in
/// one pass. A dropped output retains only the residual branch.
struct Contract {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.output_count();
  }

  static size_t elements(const Model& model) {
    return model.output_count() + model.count(derivative(AIGPU_FFN_RESIDUAL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& c = data.model.config;
    auto saved = data.temporary(Projected);
    auto residual = data.source(source(AIGPU_FFN_RESIDUAL));
    auto upstream = data.source(Upstream);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t token = i / c.output;
      size_t column = i % c.output;
      bool active;
      double factor;
      Status status = data.enabled(Enabled, token, active);
      if (status == Status::ok) {
        status = detail::keep(data, ResultMask, i, factor);
      }
      if (status != Status::ok) {
        return status;
      }
      Total projection;
      if (active && factor) {
        status = contract(data, token, column, projection);
        if (status != Status::ok) {
          return status;
        }
      }
      if (saved.data) {
        saved[i] = projection.value();
      }
      double branch = detail::channel(data, column) * c.alpha * factor;
      Total total;
      if (active && residual.data) {
        total.add(double(c.beta) * residual[i]);
      }
      multiply(total, branch, projection.high);
      multiply(total, branch, projection.low);
      status = data.write(Result, i, total.value(), metrics);
      if (status == Status::ok && data.model.wants(AIGPU_FFN_RESIDUAL)) {
        double gradient = active ? double(c.beta) * upstream[i] : 0;
        status = data.write(derivative(AIGPU_FFN_RESIDUAL), i, gradient, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status contract(const Data& data, size_t token, size_t column, Total& output) {
    auto hidden = data.temporary(Hidden);
    auto down = data.source(source(AIGPU_FFN_DOWN));
    auto bias = data.source(source(AIGPU_FFN_DOWN_BIAS));
    size_t width = data.model.config.hidden;
    if (bias.data) {
      output.add(bias[column]);
    }
    for (size_t i = 0; i < width; ++i) {
      multiply(output, down[column * width + i], hidden[token * width + i]);
    }
    return output.valid() ? Status::ok : Status::overflow;
  }
};

using Expansion = batch::Pass<Model, Expand>;
using Output = batch::Pass<Model, Contract>;

} // namespace aigpu::dnn::ffn

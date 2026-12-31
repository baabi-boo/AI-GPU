// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "product.hpp"

namespace aigpu::blas::weights {
namespace detail {

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.outgoing();
  }

  static size_t elements(const Model& m) {
    return tasks(m) + m.count(Model::derivative(AIGPU_WEIGHT_GATE))
                    + m.count(Model::derivative(AIGPU_WEIGHT_RESIDUAL));
  }

  static Status run(const Data& data, const Records& records, Interval range, Metrics& metrics) {
    static_assert(unsigned(AIGPU_WEIGHT_IDENTITY) == AIGPU_FFN_IDENTITY
                  && unsigned(AIGPU_WEIGHT_RELU) == AIGPU_FFN_RELU
                  && unsigned(AIGPU_WEIGHT_SILU) == AIGPU_FFN_SILU
                  && unsigned(AIGPU_WEIGHT_GELU) == AIGPU_FFN_GELU
                  && unsigned(AIGPU_WEIGHT_GELU_TANH) == AIGPU_FFN_GELU_TANH
                  && unsigned(AIGPU_WEIGHT_SIGMOID) == AIGPU_FFN_SIGMOID
                  && unsigned(AIGPU_WEIGHT_SQUARED_RELU) == AIGPU_FFN_SQUARED_RELU);
    const Model& model = data.model;
    const auto& c = model.config;
    auto gate = data.source(Model::source(AIGPU_WEIGHT_GATE));
    auto residual = data.source(Model::source(AIGPU_WEIGHT_RESIDUAL));
    auto upstream = data.source(Model::Upstream);
    auto delta = data.temporary(Delta);
    dnn::ffn::Config activation{};
    activation.activation = c.activation;
    for (size_t i = range.begin; i < range.end; ++i) {
      bool enabled;
      Status status = data.enabled(Model::Enabled, i / c.weight.rows, enabled);
      if (status != Status::ok) {
        return status;
      }
      dnn::ffn::ActivationPair pair;
      double branch = 0;
      double dy = 0;
      double output = 0;
      if (enabled) {
        double z;
        status = preactivation(data, records, i, z);
        if (status == Status::ok) {
          status = dnn::ffn::ActivationPair::evaluate(activation, z, pair);
        }
        if (status != Status::ok) {
          return status;
        }
        dy = upstream.data ? upstream[i] : 0;
        double multiplier = gate.data ? gate[i] : 1;
        branch = dy * multiplier;
        double skip = residual.data ? double(c.beta) * residual[i] : 0;
        output = fma(pair.value, multiplier, skip);
      }
      status = data.write(Model::Result, i, output, metrics);
      if (status == Status::ok && model.wants(AIGPU_WEIGHT_GATE)) {
        status = data.write(Model::derivative(AIGPU_WEIGHT_GATE), i, dy * pair.value, metrics);
      }
      if (status == Status::ok && model.wants(AIGPU_WEIGHT_RESIDUAL)) {
        status = data.write(Model::derivative(AIGPU_WEIGHT_RESIDUAL), i, dy * c.beta, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
      if (delta.data) {
        double value = branch * pair.slope;
        if (!__builtin_isfinite(value)) {
          return Status::overflow;
        }
        delta[i] = value;
      }
    }
    return Status::ok;
  }
};

/// Each adjoint cell is reduced by its owner. The inverse permutation
/// lets input-gradient lanes visit one packed column across all output
/// rows. No dense transpose or scatter-add workspace is needed.
struct Pullback {
  static bool required(const Model& m) {
    return m.delta();
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_WEIGHT_X))
         + m.count(Model::derivative(AIGPU_WEIGHT_BIAS));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, const Records& records, Interval range, Metrics& metrics) {
    const auto& c = data.model.config;
    auto delta = data.temporary(Delta);
    constexpr size_t dx = Model::derivative(AIGPU_WEIGHT_X);
    constexpr size_t db = Model::derivative(AIGPU_WEIGHT_BIAS);
    size_t boundary = data.model.count(dx);
    for (size_t i = range.begin; i < range.end; ++i) {
      dnn::Total sum;
      Status status;
      if (i < boundary) {
        size_t packed = records.packed(i % c.weight.cols);
        if (packed >= c.weight.cols) {
          return Status::malformed;
        }
        size_t token = i / c.weight.cols;
        for (size_t row = 0; row < c.weight.rows; ++row) {
          double weight;
          status = convert(records.value(row, packed), c.weight_type, weight);
          if (status != Status::ok) {
            return status;
          }
          dnn::ffn::multiply(sum, delta[token * c.weight.rows + row], weight);
        }
        status = data.write(dx, i, sum.value() * c.alpha, metrics);
      } else {
        size_t row = i - boundary;
        for (size_t t = 0; t < c.tokens; ++t) {
          sum.add(delta[t * c.weight.rows + row]);
        }
        status = data.write(db, row, sum.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = Projection<detail::Prepare>;
using Split = Projection<detail::Split>;
using Forward = Projection<detail::Forward>;
using Pullback = Projection<detail::Pullback>;

} // namespace aigpu::blas::weights

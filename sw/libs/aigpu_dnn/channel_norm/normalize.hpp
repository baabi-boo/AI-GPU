// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::channel_norm::detail {

/// Nonlinearities share the stable saturated-tail evaluation used by
/// the feed-forward operator. A residual is added before activation.
inline Status activate(uint32_t kind, double argument, ffn::ActivationPair& pair) {
  ffn::Config config{};
  switch (kind) {
  case AIGPU_CHANNEL_IDENTITY:
    config.activation = AIGPU_FFN_IDENTITY;
    break;
  case AIGPU_CHANNEL_RELU:
    config.activation = AIGPU_FFN_RELU;
    break;
  case AIGPU_CHANNEL_SILU:
    config.activation = AIGPU_FFN_SILU;
    break;
  case AIGPU_CHANNEL_GELU:
    config.activation = AIGPU_FFN_GELU;
    break;
  case AIGPU_CHANNEL_GELU_TANH:
    config.activation = AIGPU_FFN_GELU_TANH;
    break;
  default:
    return Status::unsupported;
  }
  return ffn::ActivationPair::evaluate(config, argument, pair);
}

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.geometry().values;
  }

  static size_t elements(const Model& m) {
    size_t dx = m.frozen() ? m.count(Model::derivative(AIGPU_CHANNEL_X)) : 0;
    return tasks(m) + dx + m.count(Model::derivative(AIGPU_CHANNEL_RESIDUAL));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    auto g = m.geometry();
    auto inputs = Inputs::read(data);
    auto gradients = data.temporary(ActivationGradient);
    auto records = data.temporary(Statistics);
    for (size_t task = range.begin; task < range.end; ++task) {
      Element cell = g.element(task);
      size_t index = g.position(cell);
      bool active;
      Status status = data.enabled(Model::Enabled, g.point(cell), active);
      if (status != Status::ok) {
        return status;
      }

      double result = 0;
      double gradient = 0;
      double dx = 0;
      if (active) {
        Record record;
        status = Record::load(records, g.record(cell), g.extent, record);
        if (status != Status::ok) {
          return status;
        }
        if (!record.count) {
          return Status::wrong_order;
        }
        double gain = inputs.scale(cell.channel);
        Total affine = scale(record.normalized(inputs.x[index]), gain);
        affine.add(inputs.shift(cell.channel));
        if (inputs.residual.data) {
          affine.add(inputs.residual[index]);
        }
        ffn::ActivationPair pair;
        status = activate(m.config.activation, affine.value(), pair);
        if (status != Status::ok) {
          return status;
        }
        result = pair.value;
        if (inputs.upstream.data) {
          gradient = pair.slope * inputs.upstream[index];
          if (!__builtin_isfinite(gradient)) {
            return Status::overflow;
          }
          if (g.frozen && m.wants(AIGPU_CHANNEL_X)) {
            dx = gradient * gain * record.inverse;
          }
        }
      }
      if (gradients.data) {
        gradients[index] = gradient;
      }
      status = data.write(Model::Result, index, result, metrics);
      if (status == Status::ok && m.wants(AIGPU_CHANNEL_RESIDUAL)) {
        status = data.write(Model::derivative(AIGPU_CHANNEL_RESIDUAL), index, gradient, metrics);
      }
      if (status == Status::ok && g.frozen && m.wants(AIGPU_CHANNEL_X)) {
        status = data.write(Model::derivative(AIGPU_CHANNEL_X), index, dx, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Gradient {
  static bool required(const Model& m) {
    return m.project();
  }

  static size_t tasks(const Model& m) {
    return m.geometry().values;
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    auto g = data.model.geometry();
    auto records = data.temporary(Statistics);
    auto projections = data.temporary(Projections);
    auto gradients = data.temporary(ActivationGradient);
    auto inputs = Inputs::read(data);
    for (size_t item = range.begin; item < range.end; ++item) {
      Element cell = g.element(item);
      bool enabled;
      Status status = data.enabled(Model::Enabled, g.point(cell), enabled);
      if (status != Status::ok) {
        return status;
      }
      size_t index = g.position(cell);
      double dx = 0;
      if (enabled) {
        size_t key = g.record(cell);
        Record record;
        Projection projection;
        status = Record::load(records, key, g.extent, record);
        if (status == Status::ok) {
          status = Projection::load(projections, key, projection);
        }
        if (status != Status::ok) {
          return status;
        }
        if (!record.count) {
          return Status::wrong_order;
        }
        Total gradient;
        ffn::multiply(gradient, gradients[index], inputs.scale(cell.channel));
        dx = projection.apply(record, record.centered(inputs.x[index]), gradient,
                              data.model.config.epsilon, g.rms);
      }
      status = data.write(Model::derivative(AIGPU_CHANNEL_X), index, dx, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::channel_norm::detail

namespace aigpu::dnn::channel_norm {

using Forward = batch::Pass<Model, detail::Forward>;
using Gradient = batch::Pass<Model, detail::Gradient>;

} // namespace aigpu::dnn::channel_norm

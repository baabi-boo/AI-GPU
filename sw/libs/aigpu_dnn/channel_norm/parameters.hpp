// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::channel_norm::detail {

/// Instance normalization updates one running statistic per channel
/// using the arithmetic mean over active instances. A completely empty
/// image contributes neither to the numerator nor to the instance count.
struct Running {
  Total mean;
  Total variance;
  size_t instances = 0;

  Status include(const Record& record) {
    if (!record.count) {
      return Status::ok;
    }
    if (record.count < 2) {
      return Status::invalid_shape;
    }
    mean.merge(record.mean);
    variance.merge(record.unbiased());
    ++instances;
    return Status::ok;
  }

  double blend(double previous, Total sum, double momentum) const {
    if (!instances || !momentum) {
      return previous;
    }
    Total observed = divide(sum, static_cast<double>(instances));
    Total result = scale(observed, momentum);
    result.add(previous);
    ffn::multiply(result, previous, -momentum);
    return result.value();
  }

  Status publish(const Data& data, const Inputs& inputs, size_t channel, Metrics& metrics) const {
    if (inputs.variance[channel] < 0) {
      return Status::invalid_argument;
    }
    double momentum = data.model.config.momentum;
    double next_mean = blend(inputs.mean[channel], mean, momentum);
    double next_variance = blend(inputs.variance[channel], variance, momentum);
    Status status = data.write(Model::UpdatedMean, channel, next_mean, metrics);
    if (status == Status::ok) {
      status = data.write(Model::UpdatedVariance, channel, next_variance, metrics);
    }
    return status;
  }
};

/// Channel gradients reduce across every instance, regardless of
/// whether the statistics are organized by channel or by group.
struct ChannelGradient {
  Total gain;
  Total bias;
  Total mean;
  Total variance;

  void include(double upstream, const Record& record, double x, double scale_value, bool frozen) {
    Total z = record.normalized(x);
    bias.add(upstream);
    gain.merge(scale(z, upstream));
    if (frozen) {
      // The two supplied populations are independent variables.
      // d/dv [(x-m)(v+eps)^(-1/2)] = -z/(2*(v+eps)).
      Total weighted;
      ffn::multiply(weighted, upstream, scale_value);
      mean.merge(scale(weighted, -record.inverse));
      Total term = scale(product(weighted, z), -.5 * record.inverse);
      variance.merge(scale(term, record.inverse));
    }
  }

  Status publish(const Data& data, size_t channel, Metrics& metrics) const {
    Status status = Status::ok;
    auto store = [&](size_t operand, Total gradient) {
      if (status == Status::ok && data.model.wants(operand)) {
        status = data.write(Model::derivative(operand), channel, gradient.value(), metrics);
      }
    };
    store(AIGPU_CHANNEL_GAIN, gain);
    store(AIGPU_CHANNEL_BIAS, bias);
    store(AIGPU_CHANNEL_MEAN, mean);
    store(AIGPU_CHANNEL_VARIANCE, variance);
    return status;
  }
};

struct Parameters {
  static bool required(const Model& m) {
    return m.update() || m.channel_gradient();
  }

  static size_t tasks(const Model& m) {
    return m.config.channels;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::UpdatedMean) + m.count(Model::UpdatedVariance)
         + m.count(Model::derivative(AIGPU_CHANNEL_GAIN))
         + m.count(Model::derivative(AIGPU_CHANNEL_BIAS))
         + m.count(Model::derivative(AIGPU_CHANNEL_MEAN))
         + m.count(Model::derivative(AIGPU_CHANNEL_VARIANCE));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    Geometry g = m.geometry();
    auto inputs = Inputs::read(data);
    auto records = data.temporary(Statistics);
    auto gradients = data.temporary(ActivationGradient);

    for (size_t channel = range.begin; channel < range.end; ++channel) {
      Running running;
      ChannelGradient gradient;
      size_t limit = !m.channel_gradient() && g.batch ? 1 : g.batches;
      for (size_t batch = 0; batch < limit; ++batch) {
        Record record;
        size_t key = g.record({batch, channel, 0});
        Status status = Record::load(records, key, g.extent, record);
        if (status != Status::ok) {
          return status;
        }
        if (m.update() && (!g.batch || !batch)) {
          status = running.include(record);
          if (status != Status::ok) {
            return status;
          }
        }
        if (!m.channel_gradient() || !record.count) {
          continue;
        }
        for (size_t site = 0; site < g.image.spatial; ++site) {
          size_t index = g.position({batch, channel, site});
          // Forward has already applied the output mask here.
          double dy = gradients[index];
          if (dy) {
            gradient.include(dy, record, inputs.x[index], inputs.scale(channel), g.frozen);
          }
        }
      }
      Status status = gradient.publish(data, channel, metrics);
      if (status == Status::ok && m.update()) {
        status = running.publish(data, inputs, channel, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::channel_norm::detail

namespace aigpu::dnn::channel_norm {

using Parameters = batch::Pass<Model, detail::Parameters>;

} // namespace aigpu::dnn::channel_norm

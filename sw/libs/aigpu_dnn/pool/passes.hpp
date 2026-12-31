// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reduction.hpp"

namespace aigpu::dnn::pool::detail {

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.results();
  }

  static size_t elements(const Model& m) {
    return tasks(m) * (m.switches() ? 3 : 1);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Domain domain;
    Status status = domain.open(data);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t b, c, site;
      domain.output.decode(i, b, c, site);
      if (data.model.thermal() && !(Domain::temperature(data, c) > 0)) {
        return Status::invalid_argument;
      }
      bool enabled;
      status = data.enabled(Model::Enabled, b * domain.output.spatial + site, enabled);
      if (status != Status::ok) {
        return status;
      }
      Local result;
      if (enabled) {
        Reduction reduction(data, domain, b, c, site);
        status = reduction.evaluate(result);
      }
      if (status == Status::ok) {
        status = result.write(data, i, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Reverse traversal sees each contribution once, including repeated
/// edge taps within a single window. Compare the winning *tap* rather
/// than only the winning pixel to avoid duplicating an extremum.
struct Scatter {
  const Data& data;
  const spatial::Tensor& output;
  size_t batch;
  size_t channel;
  double x;
  Total sum;

  Status operator()(size_t site, size_t tap) {
    size_t i = output.offset(batch, channel, site);
    double slope = data.temporary(Slope)[i];
    if (!slope) {
      return Status::ok;
    }
    const auto& m = data.model;
    auto origin = data.temporary(Origin);
    switch (m.config.mode) {
    case AIGPU_POOL_MAX:
    case AIGPU_POOL_MIN:
      if (origin[i] == static_cast<double>(tap)) {
        sum.add(slope);
      }
      break;
    case AIGPU_POOL_SUM:
    case AIGPU_POOL_MEAN:
      sum.add(slope);
      break;
    case AIGPU_POOL_RMS:
      ffn::multiply(sum, slope, x);
      break;
    case AIGPU_POOL_LP:
      if (x) {
        double ratio = __builtin_fabs(x) / origin[i];
        ffn::multiply(sum, x < 0 ? -slope : slope, pow(ratio, double(m.config.power) - 1));
      }
      break;
    case AIGPU_POOL_LOGMEANEXP:
    case AIGPU_POOL_SOFTMAX: {
      double z = (x - origin[i]) / Domain::temperature(data, channel);
      double probability = exp(z);
      if (m.config.mode == AIGPU_POOL_SOFTMAX) {
        double center = data.temporary(Center)[i];
        probability *= (1 + z) - center;
      }
      ffn::multiply(sum, slope, probability);
      break;
    }
    default:
      return Status::unsupported;
    }
    return sum.valid() ? Status::ok : Status::overflow;
  }
};

struct Backward {
  static bool required(const Model& m) {
    return m.reverse();
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_POOL_X));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Domain domain;
    Status status = domain.open(data);
    if (status != Status::ok) {
      return status;
    }
    auto input = data.source(Model::source(AIGPU_POOL_X));
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t batch, channel, site;
      domain.input.decode(i, batch, channel, site);
      Scatter gradient{data, domain.output, batch, channel, input[i], {}};
      status = domain.neighborhood.visit(site, true, gradient);
      if (status == Status::ok) {
        status = data.write(Model::derivative(AIGPU_POOL_X), i, gradient.sum.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Temperature {
  static bool required(const Model& m) {
    return m.wants(AIGPU_POOL_TEMPERATURE);
  }

  static size_t tasks(const Model& m) {
    return m.config.channels;
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const Model& m = data.model;
    auto values = data.temporary(Thermal);
    spatial::Tensor y{m.config.channels, m.dimensions().target, m.flag(AIGPU_POOL_CHANNEL_LAST)};
    for (size_t channel = range.begin; channel < range.end; ++channel) {
      Total sum;
      for (size_t b = 0; b < m.config.batches; ++b) {
        for (size_t site = 0; site < y.spatial; ++site) {
          sum.add(values[y.offset(b, channel, site)]);
        }
      }
      Status status = data.write(Model::derivative(AIGPU_POOL_TEMPERATURE), channel,
                                 sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::pool::detail

namespace aigpu::dnn::pool {

using Forward = batch::Pass<Model, detail::Forward>;
using Backward = batch::Pass<Model, detail::Backward>;
using Temperature = batch::Pass<Model, detail::Temperature>;

} // namespace aigpu::dnn::pool

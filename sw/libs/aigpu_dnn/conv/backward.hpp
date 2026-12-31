// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "filter.hpp"
#include "epilogue.hpp"

namespace aigpu::dnn::conv::detail {

/// Gather from the opposite end of the same incidence relation used
/// by the forward pass. A single owner reduces all contributions to
/// one image element even when many windows and channels overlap.
struct InputDot {
  const Mapping& map;
  Span<double> delta;
  Span<const float> weights;
  size_t batch;
  size_t input;
  Total sum;

  Status operator()(size_t site, size_t tap) {
    auto channels = map.filter.outputs(input);
    for (size_t output = channels.begin; output < channels.end; ++output) {
      size_t pos = map.y.offset(batch, output, site);
      ffn::multiply(sum, delta[pos], weights[map.filter.offset(input, output, tap)]);
    }
    return Status::ok;
  }
};

struct Input {
  static bool required(const Model& m) {
    return m.wants(AIGPU_CONV_X);
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_CONV_X));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    auto map = Mapping::from(data.model, walk.grid());
    auto delta = data.temporary(Delta);
    auto weights = data.source(Model::source(AIGPU_CONV_FILTER));
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t batch, channel, site;
      map.x.decode(i, batch, channel, site);
      InputDot dot{map, delta, weights, batch, channel, {}};
      status = walk.visit(site, !map.filter.transpose, dot);
      if (status == Status::ok) {
        Total result = scale(dot.sum, data.model.config.alpha);
        status = data.write(Model::derivative(AIGPU_CONV_X), i, result.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Filter gradients iterate the non-transposed sites in either mode.
/// A (site, tap) pair maps to a single unpadded point, so there are
/// no atomics and boundary multiplicities agree with the forward pass.
struct Coefficient {
  const Mapping& map;
  const spatial::Walk& walk;
  Span<const float> x;
  Span<double> delta;
  Span<double> lowered;

  Status sum(size_t index, size_t batches, Total& gradient) const {
    size_t input, output, tap;
    map.filter.decode(index, input, output, tap);
    for (size_t right = 0; right < walk.grid().right; ++right) {
      size_t left = 0;
      if (!lowered.data) {
        Status status = walk.source(right, tap, left);
        if (status != Status::ok) {
          return status;
        }
        if (left == walk.grid().left) {
          continue;
        }
      }
      size_t source = map.filter.transpose ? right : left;
      size_t target = map.filter.transpose ? left : right;
      for (size_t b = 0; b < batches; ++b) {
        double value = lowered.data ? lowered[map.columns.offset(b, input, right, tap)]
                                    : x[map.x.offset(b, input, source)];
        ffn::multiply(gradient, value, delta[map.y.offset(b, output, target)]);
      }
    }
    return Status::ok;
  }
};

struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_CONV_FILTER))
         + m.count(Model::derivative(AIGPU_CONV_BIAS))
         + m.count(Model::derivative(AIGPU_CONV_GAIN));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status channel(const Data& data, const spatial::Tensor& y, size_t operand,
                        size_t channel, Metrics& metrics) {
    auto upstream = data.source(Model::Upstream);
    auto delta = data.temporary(Delta);
    auto activated = data.temporary(Activated);
    Total result;
    for (size_t b = 0; b < data.model.config.batches; ++b) {
      for (size_t i = 0; i < y.spatial; ++i) {
        size_t pos = y.offset(b, channel, i);
        if (operand == AIGPU_CONV_BIAS) {
          result.add(delta[pos]);
        } else {
          ffn::multiply(result, upstream[pos], activated[pos]);
        }
      }
    }
    return data.write(Model::derivative(operand), channel, result.value(), metrics);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    const Model& m = data.model;
    auto map = Mapping::from(m, walk.grid());
    Coefficient filter{map, walk, data.source(Model::source(AIGPU_CONV_X)),
                       data.temporary(Delta), data.temporary(Lowered)};
    size_t weights = m.count(Model::derivative(AIGPU_CONV_FILTER));
    size_t bias = m.count(Model::derivative(AIGPU_CONV_BIAS));
    for (size_t i = range.begin; i < range.end; ++i) {
      if (i < weights) {
        Total gradient;
        status = filter.sum(i, m.config.batches, gradient);
        if (status == Status::ok) {
          auto result = scale(gradient, m.config.alpha);
          status = data.write(Model::derivative(AIGPU_CONV_FILTER), i, result.value(), metrics);
        }
      } else if (i - weights < bias) {
        status = channel(data, map.y, AIGPU_CONV_BIAS, i - weights, metrics);
      } else {
        status = channel(data, map.y, AIGPU_CONV_GAIN, i - weights - bias, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::conv::detail

namespace aigpu::dnn::conv {

using Input = batch::Pass<Model, detail::Input>;
using Parameters = batch::Pass<Model, detail::Parameters>;

} // namespace aigpu::dnn::conv

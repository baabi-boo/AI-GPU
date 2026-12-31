// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "filter.hpp"
#include "epilogue.hpp"

namespace aigpu::dnn::conv::detail {

/// The three traversals all present taps to the accumulator in the
/// same order. The transposed traversal can have repeated neighbors
/// for one tap when several border sites map to the same coordinate.
struct Dot {
  const Mapping& map;
  Span<const float> x;
  Span<const float> weights;
  Span<double> lowered;
  size_t batch;
  size_t output;
  size_t site;
  Total sum;

  Status operator()(size_t neighbor, size_t tap) {
    auto range = map.filter.inputs(output);
    for (size_t input = range.begin; input < range.end; ++input) {
      double a = lowered.data ? lowered[map.columns.offset(batch, input, site, tap)]
                              : x[map.x.offset(batch, input, neighbor)];
      double b = weights[map.filter.offset(input, output, tap)];
      ffn::multiply(sum, a, b);
    }
    return Status::ok;
  }

  Status gather(const spatial::Walk& walk) {
    if (!lowered.data) {
      return walk.visit(site, map.filter.transpose, *this);
    }
    for (size_t tap = 0; tap < map.columns.taps; ++tap) {
      (*this)(0, tap);
    }
    return Status::ok;
  }
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::Result);
  }

  static size_t elements(const Model& m) {
    return tasks(m) * (m.wants(AIGPU_CONV_RESIDUAL) ? 2 : 1);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    auto map = Mapping::from(data.model, walk.grid());
    auto x = data.source(Model::source(AIGPU_CONV_X));
    auto weights = data.source(Model::source(AIGPU_CONV_FILTER));
    auto lowered = data.temporary(Lowered);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t batch, channel, site;
      map.y.decode(i, batch, channel, site);
      bool active;
      status = data.enabled(Model::Enabled, batch * map.y.spatial + site, active);
      if (status != Status::ok) {
        return status;
      }
      Dot dot{map, x, weights, lowered, batch, channel, site, {}};
      if (active) {
        status = dot.gather(walk);
      }
      if (status == Status::ok) {
        status = finish(data, i, channel, dot.sum, active, metrics);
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

using Forward = batch::Pass<Model, detail::Forward>;

} // namespace aigpu::dnn::conv

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../spatial/patches.hpp"

namespace aigpu::dnn::conv::detail {

/// Each filter row belongs to a single contiguous group. The group
/// is implicit in the leading channel, so the remaining subscript is
/// always local. Reversing the relation swaps which channel is local.
struct Filter {
  size_t incoming;
  size_t outgoing;
  size_t taps;
  bool transpose;

  size_t offset(size_t input, size_t output, size_t tap) const {
    size_t row = transpose ? input * outgoing + output % outgoing
                           : output * incoming + input % incoming;
    return row * taps + tap;
  }

  void decode(size_t index, size_t& input, size_t& output, size_t& tap) const {
    size_t row = index / taps;
    if (transpose) {
      input = row / outgoing;
      output = (input / incoming) * outgoing + row % outgoing;
    } else {
      output = row / incoming;
      input = (output / outgoing) * incoming + row % incoming;
    }
    tap = index % taps;
  }

  Interval inputs(size_t output) const {
    size_t begin = (output / outgoing) * incoming;
    return {begin, begin + incoming};
  }

  Interval outputs(size_t input) const {
    size_t begin = (input / incoming) * outgoing;
    return {begin, begin + outgoing};
  }
};

struct Mapping {
  spatial::Tensor x;
  spatial::Tensor y;
  spatial::Patches columns;
  Filter filter;

  static Mapping from(const Model& m, const Grid& grid) {
    bool last = m.flag(AIGPU_CONV_CHANNEL_LAST);
    const auto& c = m.config;
    return {{c.input, grid.inputs(), last}, {c.output, grid.outputs(), last},
            {c.input, grid.right, grid.taps, false},
            {m.fanin(), m.fanout(), grid.taps, m.transposed()}};
  }
};

struct Lower {
  static bool required(const Model& m) {
    return m.lowered();
  }

  static size_t tasks(const Model& m) {
    return m.count(Lowered);
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    auto map = Mapping::from(data.model, walk.grid());
    spatial::Extract gather(walk, map.x, map.columns);
    auto source = data.source(Model::source(AIGPU_CONV_X));
    auto columns = data.temporary(Lowered);
    for (size_t i = range.begin; i < range.end; ++i) {
      status = gather.read(source, i, columns[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::conv::detail

namespace aigpu::dnn::conv {

using Lower = batch::Pass<Model, detail::Lower>;

} // namespace aigpu::dnn::conv

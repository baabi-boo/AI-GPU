// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::grid::detail {

/// A tensor product of the precomputed axis stencils. A missing
/// axis selects the channel fill for the whole Cartesian sample.
class Footprint {
public:
  static constexpr size_t missing = SIZE_MAX;

  Status read(const Data& data, size_t point) {
    rank_ = 0;
    const auto& model = data.model;
    if (point >= model.points()) {
      return Status::invalid_argument;
    }
    size_t rank = model.config.shape.rank;
    if (!rank || rank > dimensions) {
      return Status::invalid_shape;
    }
    auto table = data.temporary(Taps);
    for (size_t i = 0; i < rank; ++i) {
      size_[i] = model.length(i);
      Status status = Stencil::load(table, point * rank + i, model.config.mode, size_[i], taps_[i]);
      if (status != Status::ok) {
        return status;
      }
      // Use the same interpolation anchor as the stencil correction.
      size_t largest = 0;
      for (size_t j = 1; j < taps_[i].size(); ++j) {
        if (__builtin_fabs(taps_[i][j].value) > __builtin_fabs(taps_[i][largest].value)) {
          largest = j;
        }
      }
      anchor_[i] = largest;
      cursor_[i] = 0;
    }
    rank_ = rank;
    return Status::ok;
  }

  bool next() {
    for (size_t d = 0; d < dimensions && d < rank_; ++d) {
      if (++cursor_[d] < taps_[d].size()) {
        return true;
      }
      cursor_[d] = 0;
    }
    return false;
  }

  size_t source(size_t along = dimensions) const {
    size_t site = 0;
    for (size_t d = dimensions; d; --d) {
      if (d > rank_) {
        continue;
      }
      size_t i = d - 1;
      size_t slot = i == along ? anchor_[i] : cursor_[i];
      int64_t pos = taps_[i][slot].index;
      if (pos == -1) {
        return missing;
      }
      site = site * size_[i] + static_cast<size_t>(pos);
    }
    return site;
  }

  double weight(size_t along = dimensions) const {
    double coefficient = 1;
    for (size_t d = 0; d < dimensions && d < rank_; ++d) {
      const auto& tap = taps_[d][cursor_[d]];
      coefficient *= d == along ? tap.slope : tap.value;
    }
    return coefficient;
  }

private:
  size_t rank_ = 0;
  Stencil taps_[dimensions];
  uint32_t size_[dimensions]{};
  size_t anchor_[dimensions]{};
  size_t cursor_[dimensions]{};
};

struct Image {
  spatial::Tensor source;
  spatial::Tensor target;
  Span<const float> x;
  Span<const float> fill;
  Span<const float> dy;

  static Image describe(const Data& data) {
    const auto& m = data.model;
    const auto& s = m.config.shape;
    return {{s.channels, m.pixels(s.input), m.last()},
            {s.channels, m.pixels(s.output), m.last()},
            data.source(Model::source(AIGPU_GRID_X)), data.source(Model::source(AIGPU_GRID_FILL)),
            data.source(Model::Upstream)};
  }

  double fetch(size_t batch, size_t channel, size_t position) const {
    if (position == Footprint::missing) {
      return fill.data ? fill[channel] : 0;
    }
    return x[source.offset(batch, channel, position)];
  }
};

} // namespace aigpu::dnn::grid::detail

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "interpolate.hpp"

namespace aigpu::dnn::roi::detail {

/// A quantized bin is the intersection of a closed-open, integer
/// interval per axis with the unpadded input. Fractional boundaries
/// between bins can include the same integer in adjacent bins.
struct IntegerBin {
  size_t rank = 0;
  size_t count = 0;
  uint32_t first[dimensions]{};
  uint32_t extent[dimensions]{};
  uint32_t pitch[dimensions]{};

  static Status describe(const Layout& layout, const Region& region, size_t bin, IntegerBin& result) {
    if (!region.active || !layout.rank || layout.rank > dimensions
        || bin >= layout.geometry.pooled.total) {
      return Status::invalid_argument;
    }
    IntegerBin bounds;
    bounds.rank = layout.rank;
    bounds.count = 1;
    for (size_t end = layout.rank; end > 0; --end) {
      size_t d = end - 1;
      uint32_t width = layout.geometry.pooled.sizes[d];
      uint32_t input = layout.geometry.input.sizes[d];
      if (!width || !input) {
        return Status::invalid_shape;
      }
      const Axis& axis = region.axes[d];
      if (!(axis.width >= 1 && axis.width <= UINT32_MAX && __builtin_fabs(axis.origin) <= UINT32_MAX)) {
        return Status::invalid_shape;
      }
      uint64_t n = static_cast<uint64_t>(axis.width);
      int64_t origin = static_cast<int64_t>(axis.origin);
      uint64_t i = bin % width;
      bin /= width;
      uint64_t begin = i * n / width;
      uint64_t stop = (i + 1) * n;
      uint64_t limit = stop / width + (stop % width != 0);
      uint32_t first = clamp(origin + int64_t(begin), input);
      uint32_t last = clamp(origin + int64_t(limit), input);
      bounds.first[d] = first;
      bounds.extent[d] = last - first;
      bounds.pitch[d] = input;
      if (!kernels::checked_mul(bounds.count, bounds.extent[d], bounds.count)) {
        return Status::overflow;
      }
    }
    result = bounds;
    return Status::ok;
  }

  Status site(size_t ordinal, size_t& result) const {
    if (ordinal >= count || !rank || rank > dimensions) {
      return Status::invalid_argument;
    }
    size_t site = 0;
    size_t stride = 1;
    for (size_t end = rank; end > 0; --end) {
      size_t d = end - 1;
      if (!extent[d] || extent[d] > pitch[d] || first[d] > pitch[d] - extent[d]) {
        return Status::malformed;
      }
      size_t coordinate = first[d] + ordinal % extent[d];
      ordinal /= extent[d];
      size_t next;
      if (!kernels::checked_mul(stride, pitch[d], next)) {
        return Status::overflow;
      }
      site += coordinate * stride;
      stride = next;
    }
    if (ordinal) {
      return Status::malformed;
    }
    result = site;
    return Status::ok;
  }

private:
  static uint32_t clamp(int64_t index, uint32_t n) {
    return index <= 0 ? 0 : (index >= n ? n : static_cast<uint32_t>(index));
  }
};

/// Retain the ordinal within a bin. A maximum chooses the first
/// sample on ties, even at a repeated image boundary. Empty clipped
/// bins and disabled regions have value zero and no gradient.
struct Selection {
  Total sum;
  double best = 0;
  size_t index = 0;

  void include(double value, size_t position, bool maximum) {
    if (maximum) {
      if (!position || value > best) {
        best = value;
        index = position;
      }
    } else {
      sum.add(value);
    }
  }

  double result(bool maximum, size_t count) const {
    if (!count) {
      return 0;
    }
    return maximum ? best : sum.value() / count;
  }

  static Status restrict_to(Span<double> winners, size_t index, size_t count, Interval& range) {
    range = {0, count};
    if (!count || !winners.data) {
      return Status::ok;
    }
    if (index >= winners.size) {
      return Status::insufficient_storage;
    }
    double encoded = winners[index];
    if (!(encoded >= 0 && encoded < double(count) && encoded <= 0x1p53)
        || double(size_t(encoded)) != encoded) {
      return Status::malformed;
    }
    size_t winner = static_cast<size_t>(encoded);
    range = {winner, winner + 1};
    return Status::ok;
  }
};

struct Bin {
  size_t count = 0;
  IntegerBin integers;
  Cell cell{};

  Status open(const Model& model, const Layout& layout, const Region& region, Cell key) {
    count = 0;
    cell = key;
    if (!region.active) {
      return Status::ok;
    }
    if (model.quantized()) {
      Status status = IntegerBin::describe(layout, region, cell.bin, integers);
      if (status != Status::ok) {
        return status;
      }
      count = integers.count;
    } else {
      count = region.count;
    }
    return Status::ok;
  }

  Status read(const Data& data, const Layout& layout, const Region& region, size_t channel,
              Selection& selection) const {
    if (data.model.quantized()) {
      auto image = data.source(Model::source(AIGPU_ROI_X));
      size_t input = layout.input(channel, cell.bin);
      for (size_t i = 0; i < count; ++i) {
        size_t site;
        Status status = integers.site(i, site);
        if (status != Status::ok) {
          return status;
        }
        size_t index = layout.source.offset(region.batch, input, site);
        selection.include(image[index], i, data.model.maximum());
      }
    } else {
      for (size_t i = 0; i < count; ++i) {
        Sample sample;
        Status status = sample.open(data, layout, region, cell, i, false);
        spatial::Interpolation x;
        if (status == Status::ok) {
          status = sample.read(data, layout, region, channel, cell.bin, x);
        }
        if (status != Status::ok) {
          return status;
        }
        selection.include(x.sample, i, data.model.maximum());
      }
    }
    return Status::ok;
  }

  Status scatter(const Data& data, const Layout& layout, const Region& region,
                 size_t index, spatial::Accumulator& output) const {
    if (!count) {
      return Status::ok;
    }
    Interval selected;
    double upstream;
    Status status = seed(data, layout, index, selected, upstream);
    if (status != Status::ok || !upstream) {
      return status;
    }
    for (size_t i = selected.begin; i < selected.end; ++i) {
      if (data.model.quantized()) {
        size_t site;
        status = integers.site(i, site);
        if (status == Status::ok) {
          status = output.add(site, 1, upstream);
        }
      } else {
        Sample sample;
        status = sample.open(data, layout, region, cell, i, false);
        if (status == Status::ok) {
          status = sample.scatter(output, upstream);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status reverse(const Data& data, const Layout& layout, const Region& region,
                 size_t channel, size_t index, Jacobian& jacobian) const {
    Interval selected;
    double upstream;
    Status status = seed(data, layout, index, selected, upstream);
    if (status != Status::ok || !upstream) {
      return status;
    }
    for (size_t i = selected.begin; i < selected.end; ++i) {
      Sample sample;
      status = sample.open(data, layout, region, cell, i, true);
      spatial::Interpolation x;
      if (status == Status::ok) {
        status = sample.read(data, layout, region, channel, cell.bin, x);
      }
      if (status == Status::ok) {
        status = sample.differentiate(data.model, region, x, upstream, jacobian);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status seed(const Data& data, const Layout& layout, size_t index, Interval& selection,
              double& upstream) const {
    auto dy = data.source(Model::Upstream);
    if (!count || !dy.data || index >= dy.size) {
      return Status::invalid_argument;
    }
    Status status = Selection::restrict_to(data.temporary(Winner), index, count, selection);
    if (status != Status::ok) {
      return status;
    }
    upstream = layout.weight(cell) * dy[index] / (selection.end - selection.begin);
    return Status::ok;
  }
};

} // namespace aigpu::dnn::roi::detail

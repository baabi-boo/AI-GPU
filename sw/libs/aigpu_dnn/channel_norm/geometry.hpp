// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../spatial/bins.hpp"
#include "../batch/contract.hpp"

namespace aigpu::dnn::channel_norm {

using Config = aigpu_channel_shape;
using Arrays = aigpu_channel_arrays;
using Sizes = aigpu_channel_sizes;
using kernels::Interval;

struct Element {
  size_t batch;
  size_t channel;
  size_t site;
};

/// Statistics have one record per channel, instance-channel pair or
/// instance-group pair. Partition in the same order for either public
/// layout, so a transpose changes only the address calculation.
struct Geometry {
  spatial::Tensor image;
  size_t batches = 0;
  size_t records = 0;
  size_t extent = 0;
  size_t partitions = 0;
  size_t values = 0;
  size_t per_group = 0;
  bool batch = false;
  bool frozen = false;
  bool rms = false;

  static Status describe(const Config& c, Geometry& result) {
    Geometry g;
    if (!c.batches || !c.channels || c.rank > spatial::dimensions) {
      return Status::invalid_shape;
    }
    g.batches = c.batches;
    size_t sites = 1;
    for (size_t d = 0; d < spatial::dimensions; ++d) {
      if (d < c.rank) {
        if (!c.input[d]) {
          return Status::invalid_shape;
        }
        if (!kernels::checked_mul(sites, c.input[d], sites)) {
          return Status::overflow;
        }
      } else if (c.input[d]) {
        return Status::invalid_argument;
      }
    }
    g.image = {c.channels, sites, bool(c.controls & AIGPU_CHANNEL_LAST)};
    if (!kernels::checked_mul(c.channels, sites, g.values)
        || !kernels::checked_mul(g.values, g.batches, g.values)) {
      return Status::overflow;
    }
    g.rms = c.controls & AIGPU_CHANNEL_RMS;
    g.frozen = c.mode == AIGPU_CHANNEL_FROZEN;
    g.batch = c.mode == AIGPU_CHANNEL_BATCH || g.frozen;
    if (c.mode == AIGPU_CHANNEL_GROUP) {
      if (!c.groups || c.channels % c.groups) {
        return Status::invalid_shape;
      }
      g.per_group = c.channels / c.groups;
    } else {
      if (c.groups || g.rms) {
        return Status::invalid_argument;
      }
      g.per_group = 1;
    }
    g.records = g.batch ? c.channels : g.batches * c.channels / g.per_group;
    g.extent = g.values / g.records;
    if (g.extent > (UINT64_C(1) << 53)) {
      return Status::overflow;
    }
    if (g.frozen) {
      if (c.partitions) {
        return Status::invalid_argument;
      }
    } else if (!c.partitions || c.partitions > 256 || c.partitions > g.extent) {
      return Status::invalid_shape;
    }
    g.partitions = c.partitions;
    result = g;
    return Status::ok;
  }

  size_t partials() const {
    return records * partitions;
  }

  size_t position(const Element& cell) const {
    return image.offset(cell.batch, cell.channel, cell.site);
  }

  size_t point(const Element& cell) const {
    return cell.batch * image.spatial + cell.site;
  }

  size_t record(const Element& cell) const {
    return batch ? cell.channel : (cell.batch * image.channels + cell.channel) / per_group;
  }

  /// Recover the image element from the canonical channel-major
  /// traversal. A single item per worker can publish a distinct cell.
  Element element(size_t item) const {
    size_t plane = item / image.spatial;
    return {plane / image.channels, plane % image.channels, item % image.spatial};
  }

  Element observation(size_t record, size_t index) const {
    size_t plane = batch ? (index / image.spatial) * image.channels + record
                         : record * per_group + index / image.spatial;
    return {plane / image.channels, plane % image.channels, index % image.spatial};
  }

  Status slice(size_t task, Interval& range) const {
    if (task >= partials() || !partitions) {
      return Status::invalid_argument;
    }
    return kernels::partition(extent, partitions, task % partitions, range);
  }
};

} // namespace aigpu::dnn::channel_norm

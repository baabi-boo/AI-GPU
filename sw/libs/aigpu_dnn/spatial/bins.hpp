// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::dnn::spatial {

/// Adjacent adaptive pooling intervals share a sample whenever the
/// corresponding rational boundary falls strictly inside a pixel.
/// The inverse interval uses the same construction with extents
/// swapped. Integer endpoints avoid roundoff at exact boundaries.
struct Bin {
  size_t first = 0;
  size_t end = 0;

  static Bin neighbors(uint32_t size, uint32_t count, size_t index) {
    if (!count || index >= count) {
      return {};
    }
    uint64_t low = uint64_t(size) * index;
    uint64_t high = low + size;
    return {static_cast<size_t>(low / count),
            static_cast<size_t>(high / count + (high % count != 0))};
  }
};

struct Extents {
  uint32_t sizes[dimensions]{};
  size_t total = 0;

  static Status describe(uint32_t rank, const uint32_t (&values)[dimensions], Extents& output) {
    if (!rank || rank > dimensions) {
      return Status::invalid_shape;
    }
    Extents shape;
    shape.total = 1;
    for (size_t i = 0; i < dimensions; ++i) {
      if (i < rank) {
        if (!values[i]) {
          return Status::invalid_shape;
        }
        if (!kernels::checked_mul(shape.total, values[i], shape.total)) {
          return Status::overflow;
        }
      } else if (values[i]) {
        return Status::invalid_argument;
      }
      shape.sizes[i] = values[i];
    }
    output = shape;
    return Status::ok;
  }

  void copy(uint32_t (&values)[dimensions]) const {
    for (size_t i = 0; i < dimensions; ++i) {
      values[i] = sizes[i];
    }
  }
};

/// A validated pair of grids. An adaptive box can shrink or expand
/// either dimension independently, without a large common denominator.
class Bins {
public:
  static Status describe(uint32_t rank, const uint32_t (&image)[dimensions],
                         const uint32_t (&target)[dimensions], Bins& result) {
    Bins bins;
    Status status = Extents::describe(rank, image, bins.image_);
    if (status == Status::ok) {
      status = Extents::describe(rank, target, bins.target_);
    }
    if (status == Status::ok) {
      bins.rank_ = rank;
      result = bins;
    }
    return status;
  }

  bool ready() const {
    return rank_ != 0;
  }

  Extents image() const {
    return image_;
  }

  Extents target() const {
    return target_;
  }

  template <typename Visitor>
  Status visit(size_t site, bool reverse, Visitor& visitor) const {
    const auto& source = reverse ? target_ : image_;
    const auto& query = reverse ? image_ : target_;
    if (site >= query.total) {
      return Status::invalid_argument;
    }
    size_t index = site;
    Bin ranges[dimensions];
    size_t cursor[dimensions]{};
    for (size_t d = rank_; d; --d) {
      size_t i = d - 1;
      size_t coordinate = index % query.sizes[i];
      index /= query.sizes[i];
      ranges[i] = Bin::neighbors(source.sizes[i], query.sizes[i], coordinate);
      cursor[i] = ranges[i].first;
    }
    // Taps for an adaptive interval are named by their unpadded
    // source sites. A tie therefore selects the first row-major site.
    for (;;) {
      size_t neighbor = 0;
      for (size_t i = 0; i < rank_; ++i) {
        neighbor = neighbor * source.sizes[i] + cursor[i];
      }
      Status status = visitor(neighbor, reverse ? site : neighbor);
      if (status != Status::ok) {
        return status;
      }
      size_t d = rank_;
      while (d) {
        size_t j = d - 1;
        if (++cursor[j] < ranges[j].end) {
          break;
        }
        cursor[j] = ranges[j].first;
        --d;
      }
      if (!d) {
        return Status::ok;
      }
    }
  }

private:
  Extents image_;
  Extents target_;
  size_t rank_ = 0;
};

} // namespace aigpu::dnn::spatial

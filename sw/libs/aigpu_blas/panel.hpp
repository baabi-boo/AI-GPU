// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "wmma.hpp"

namespace aigpu::blas::wmma {

enum class Side : uint8_t { left, right };

struct alignas(8) Pruning {
  uint64_t removed = 0;
  uint64_t retained_nonzero = 0;
  double squared_error = 0;
  float max_error = 0;
  uint32_t reserved = 0;
};

struct PanelInfo {
  uint32_t lines = 0;
  uint32_t depth = 0;
  float tensor_scale = 1;
  Side side = Side::left;
  Policy policy = Policy::dense;
  Format format = Format::f16;
  Scaling scaling = Scaling::uniform;

  bool left() const {
    return side == Side::left;
  }

  quant::Specification spec() const {
    return {format, scaling, tensor_scale};
  }

  Problem problem() const {
    return {left() ? lines : 1, left() ? 1 : lines, depth, format, scaling, policy};
  }

  quant::Shape shape() const {
    auto layout = left() ? kernels::Layout::row_major : kernels::Layout::column_major;
    return {left() ? lines : depth, left() ? depth : lines, layout, spec()};
  }

  Status check() const {
    if (side != Side::left && side != Side::right) {
      return Status::invalid_argument;
    }
    if (side == Side::right && policy != Policy::dense) {
      return Status::unsupported;
    }
    if (format == Format::i8 && tensor_scale != 1) {
      return Status::unsupported;
    }
    Status status = spec().check();
    return status == Status::ok ? problem().check() : status;
  }

  static Status describe(Side side, quant::Shape shape, Policy policy, PanelInfo& info) {
    if (!kernels::valid_layout(shape.layout)) {
      return Status::invalid_layout;
    }
    if (shape.rows > UINT32_MAX || shape.cols > UINT32_MAX) {
      return Status::overflow;
    }
    auto rows = static_cast<uint32_t>(shape.rows);
    auto cols = static_cast<uint32_t>(shape.cols);
    bool left = side == Side::left;
    PanelInfo proposed{left ? rows : cols, left ? cols : rows, shape.spec.tensor_scale,
                       side, policy, shape.spec.format, shape.spec.scaling};
    Status status = proposed.check();
    if (status != Status::ok) {
      return status;
    }
    if (proposed.scaling != Scaling::uniform && proposed.shape().layout != shape.layout) {
      return Status::invalid_layout;
    }
    info = proposed;
    return Status::ok;
  }
};

struct PanelMap {
  PanelInfo info;
  Geometry geometry;

  static Status compute(PanelInfo info, PanelMap& result) {
    Status status = info.check();
    if (status != Status::ok) {
      return status;
    }
    PanelMap map;
    map.info = info;
    status = Geometry::compute(info.problem(), map.geometry);
    if (status != Status::ok) {
      return status;
    }
    size_t slots;
    if (!kernels::checked_mul(map.padded_lines(), map.padded_depth(), slots)
        || map.value_bytes() > PTRDIFF_MAX || map.scale_bytes() > PTRDIFF_MAX
        || map.selector_bytes() > PTRDIFF_MAX) {
      return Status::overflow;
    }
    result = map;
    return Status::ok;
  }

  size_t lines_per_tile() const {
    return info.left() ? tile_m : tile_n;
  }

  size_t sections() const {
    return info.left() ? geometry.rows_per_grid : geometry.cols_per_grid;
  }

  size_t padded_lines() const {
    return sections() * lines_per_tile();
  }

  size_t padded_depth() const {
    return geometry.steps * geometry.tile_k;
  }

  size_t stride() const {
    return info.left() ? geometry.a_line_bytes : geometry.b_line_bytes;
  }

  size_t value_bytes() const {
    return info.left() ? geometry.a_bytes : geometry.b_bytes;
  }

  size_t scale_bytes() const {
    return info.left() ? geometry.scale_a_bytes : geometry.scale_b_bytes;
  }

  size_t selector_bytes() const {
    return geometry.sparse_bytes;
  }

  Status bytes(size_t& total) const {
    size_t sum;
    if (!kernels::checked_add(value_bytes(), scale_bytes(), sum)
        || !kernels::checked_add(sum, selector_bytes(), sum) || sum > PTRDIFF_MAX) {
      return Status::overflow;
    }
    total = sum;
    return Status::ok;
  }

  size_t selector_bit(size_t row, size_t k) const {
    size_t step = k / geometry.tile_k;
    size_t section = row / tile_m * geometry.steps + step;
    size_t half = geometry.tile_k / 2;
    size_t ratio = half / 4;
    size_t lane = k % half;
    size_t bank = ((row % tile_m) / 4) * 2 + (k % geometry.tile_k) / half;
    // Two adjacent packed groups feed opposite halves of a gather word.
    size_t reg = lane / ratio;
    size_t swizzled = (reg / 2 + 2 * (reg % 2)) * ratio + lane % ratio;
    size_t bit = (row % 4) * half + swizzled;
    size_t word = (bit / 32) * 4 + bank;
    return section * geometry.sparse_tile_bytes * 8 + word * 32 + bit % 32;
  }

  size_t scale_byte(size_t line, size_t k) const {
    size_t step = k / geometry.tile_k;
    size_t section = line / warp_size * geometry.steps + step;
    size_t width = info.spec().group_size();
    size_t groups = geometry.tile_k / width;
    size_t local = (line % warp_size) * groups + (k % geometry.tile_k) / width;
    return section * bytes_per_scale_tile + local;
  }
};

struct alignas(8) PackedBuffers {
  Buffer values;
  Buffer scales;
  Buffer selectors;

  Status check(const PanelMap& map) const {
    Status status = values.check(map.value_bytes(), 4);
    if (status != Status::ok) {
      return status;
    }
    status = scales.check(map.scale_bytes(), 4);
    if (status != Status::ok) {
      return status;
    }
    status = selectors.check(map.selector_bytes(), 4);
    if (status != Status::ok) {
      return status;
    }
    if (values.region().overlaps(scales.region()) || values.region().overlaps(selectors.region())
        || scales.region().overlaps(selectors.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  bool overlaps(kernels::Region region) const {
    return values.region().overlaps(region) || scales.region().overlaps(region)
        || selectors.region().overlaps(region);
  }

  /// Carve the value, scale and selector planes out of one aligned allocation.
  static Status bind(const PanelMap& map, Buffer backing, PackedBuffers& output) {
    size_t bytes;
    Status status = map.bytes(bytes);
    if (status != Status::ok) {
      return status;
    }
    status = backing.check(bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    PackedBuffers split{};
    split.values = {backing.address, map.value_bytes()};
    uint64_t position = backing.address + map.value_bytes();
    if (map.scale_bytes() != 0) {
      split.scales = {position, map.scale_bytes()};
      position += map.scale_bytes();
    }
    if (map.selector_bytes() != 0) {
      split.selectors = {position, map.selector_bytes()};
    }
    output = split;
    return Status::ok;
  }
};

static_assert(sizeof(PanelInfo) == 16 && sizeof(Pruning) == 32 && sizeof(PackedBuffers) == 48);

} // namespace aigpu::blas::wmma

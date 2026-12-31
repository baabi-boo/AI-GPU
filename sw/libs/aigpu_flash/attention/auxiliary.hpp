// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "bitmap.hpp"
#include "../training.hpp"

namespace aigpu::flash::attention {

/// Non-tensor operands share one compact upload. The bitmap size is
/// independent of how many dimensions the original input broadcasts.
enum class Field : uint8_t {
  sequences,
  rotary,
  offsets,
  columns,
  mask,
  keep,
  count
};

inline constexpr size_t fields = static_cast<size_t>(Field::count);

struct Slice {
  size_t offset = 0;
  size_t bytes = 0;
};

struct Side {
  Buffer sequences;
  Buffer rotary;
  Buffer offsets;
  Buffer columns;
  Buffer mask;
  Buffer keep;
};

class Auxiliary {
public:
  static Status plan(const Geometry& grid, const aigpu_attn_shape& shape, Auxiliary& result) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    Auxiliary next;
    if (shape.flags & AIGPU_ATTN_SEQUENCES) {
      status = next.reserve(Field::sequences, grid.batches, sizeof(Sequence));
    }
    if (status == Status::ok) {
      status = next.rotations(grid, shape);
    }
    if (status == Status::ok) {
      status = next.sparse(grid, shape);
    }
    if (status == Status::ok && (shape.flags & AIGPU_ATTN_MASK)) {
      status = Bitmap::plan(grid, {shape.mask_axes}, next.visibility_);
    }
    if (status == Status::ok && (shape.flags & AIGPU_ATTN_KEEP)) {
      status = Bitmap::plan(grid, {shape.keep_axes}, next.keep_);
    }
    if (status == Status::ok) {
      status = next.reserve(Field::mask, next.visibility_.bytes(), sizeof(uint8_t));
    }
    if (status == Status::ok) {
      status = next.reserve(Field::keep, next.keep_.bytes(), sizeof(uint8_t));
    }
    if (status == Status::ok) {
      result = next;
    }
    return status;
  }

  Slice slice(Field field) const {
    size_t index = static_cast<size_t>(field);
    return index < fields ? slots_[index] : Slice{};
  }

  size_t bytes() const {
    return bytes_;
  }

  size_t entries(Field field) const {
    auto length = slice(field).bytes;
    switch (field) {
    case Field::sequences:
      return length / sizeof(Sequence);
    case Field::rotary:
      return length / sizeof(float);
    case Field::offsets:
    case Field::columns:
      return length / sizeof(uint32_t);
    case Field::mask:
      return visibility_.elements();
    case Field::keep:
      return keep_.elements();
    default:
      return 0;
    }
  }

  const Bitmap& visibility() const & {
    return visibility_;
  }

  const Bitmap& visibility() const && = delete;

  const Bitmap& keep() const & {
    return keep_;
  }

  const Bitmap& keep() const && = delete;

  /// Resolve a storage block to typed kernel operands. A block with no
  /// metadata uses an absent buffer and requires no device allocation.
  Status bind(Buffer allocation, Side& output) const {
    Status status = allocation.check(bytes_, alignof(uint32_t));
    if (status != Status::ok) {
      return status;
    }
    Side side;
    auto place = [&](Field field, Buffer& result) {
      auto span = slice(field);
      if (status == Status::ok && span.bytes) {
        status = allocation.subrange(span.offset, span.bytes, result);
      }
    };
    place(Field::sequences, side.sequences);
    place(Field::rotary, side.rotary);
    place(Field::offsets, side.offsets);
    place(Field::columns, side.columns);
    place(Field::mask, side.mask);
    place(Field::keep, side.keep);
    if (status == Status::ok) {
      output = side;
    }
    return status;
  }

private:
  Slice slots_[fields]{};
  size_t bytes_ = 0;
  Bitmap visibility_;
  Bitmap keep_;

  Status reserve(Field field, size_t count, size_t size) {
    if (!count) {
      return Status::ok;
    }
    Slice segment{bytes_, 0};
    if (!kernels::checked_mul(count, size, segment.bytes)
        || !kernels::checked_add(bytes_, segment.bytes, bytes_) || bytes_ > PTRDIFF_MAX) {
      return Status::overflow;
    }
    slots_[static_cast<size_t>(field)] = segment;
    return Status::ok;
  }

  Status rotations(const Geometry& grid, const aigpu_attn_shape& shape) {
    if (!shape.rotary_features) {
      return shape.first_feature || shape.positions || shape.first_position || shape.pairing
           ? Status::invalid_argument : Status::ok;
    }
    if (shape.pairing > AIGPU_ATTN_ROTARY_SPLIT_HALF || shape.first_feature > grid.width
        || shape.rotary_features > grid.width - shape.first_feature) {
      return Status::invalid_argument;
    }
    Rotary rotation;
    rotation.first_position = shape.first_position;
    rotation.positions = shape.positions;
    rotation.first_feature = shape.first_feature;
    rotation.features = shape.rotary_features;
    size_t count;
    Status status = rotation.capacity(count);
    if (status != Status::ok) {
      return status;
    }
    if (!(shape.flags & AIGPU_ATTN_SEQUENCES)
        && (!rotation.covers(0) || !rotation.covers(grid.queries - 1) || !rotation.covers(grid.keys - 1))) {
      return Status::invalid_shape;
    }
    return reserve(Field::rotary, count, sizeof(Coefficients));
  }

  Status sparse(const Geometry& grid, const aigpu_attn_shape& shape) {
    if (!shape.query_block) {
      return shape.key_block || shape.block_scope || shape.block_entries
           ? Status::invalid_argument : Status::ok;
    }
    if (!shape.key_block || shape.block_scope > AIGPU_ATTN_BLOCK_BATCH_HEAD) {
      return Status::invalid_argument;
    }
    BlockPattern format;
    format.query_block = shape.query_block;
    format.key_block = shape.key_block;
    format.scope = static_cast<BlockScope>(shape.block_scope);
    size_t rows = format.table_rows(grid);
    size_t columns = kernels::ceil_div(grid.keys, shape.key_block);
    size_t capacity;
    if (kernels::checked_mul(rows, columns, capacity) && capacity < shape.block_entries) {
      return Status::invalid_shape;
    }
    size_t length;
    if (!kernels::checked_add(rows, 1, length)) {
      return Status::overflow;
    }
    Status status = reserve(Field::offsets, length, sizeof(uint32_t));
    if (status != Status::ok) {
      return status;
    }
    return reserve(Field::columns, shape.block_entries, sizeof(uint32_t));
  }
};

static_assert(sizeof(Sequence) == sizeof(aigpu_attn_sequence));
static_assert(sizeof(Coefficients) == 2 * sizeof(float));
static_assert(alignof(Sequence) == alignof(uint32_t) && alignof(Coefficients) == alignof(uint32_t));

} // namespace aigpu::flash::attention

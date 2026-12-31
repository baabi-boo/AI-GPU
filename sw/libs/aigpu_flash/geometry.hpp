// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_dnn/logits.hpp"

namespace aigpu::flash {

using kernels::Buffer;
using kernels::Interval;
using kernels::Layout;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Chunk;
using tensor::Metrics;
using tensor::Tensor;
using dnn::narrow;
using dnn::records;
using dnn::require_shape;

enum class Order : uint8_t { token_major, head_major };

struct Coordinate {
  size_t batch;
  size_t token;
  size_t head;
};

/// Flatten B,T,H,D into one row per head vector. Keys and values share
/// their addressing scheme. Their head count can divide the query count.
struct alignas(8) Geometry {
  uint32_t batches = 0;
  uint32_t queries = 0;
  uint32_t keys = 0;
  uint32_t heads = 0;
  uint32_t kv_heads = 0;
  uint32_t width = 0;
  uint32_t values = 0;
  Order order = Order::token_major;
  uint8_t reserved[3]{};

  Status check() const {
    if (reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    if (order != Order::token_major && order != Order::head_major) {
      return Status::invalid_layout;
    }
    if (!batches || !queries || !keys || !heads || !kv_heads || !width || !values
        || heads % kv_heads) {
      return Status::invalid_shape;
    }
    if (batches > UINT32_MAX / heads / queries || batches > UINT32_MAX / kv_heads / keys) {
      return Status::overflow;
    }
    return Status::ok;
  }

  size_t group_size() const {
    return heads / kv_heads;
  }

  size_t kv_head(size_t query_head) const {
    return query_head / group_size();
  }

  size_t query_rows() const {
    return static_cast<size_t>(batches) * queries * heads;
  }

  size_t kv_rows() const {
    return static_cast<size_t>(batches) * keys * kv_heads;
  }

  size_t query_row(Coordinate index) const {
    return flatten(index, queries, heads);
  }

  size_t kv_row(Coordinate index) const {
    return flatten(index, keys, kv_heads);
  }

  Coordinate query(size_t row) const {
    return unflatten(row, queries, heads);
  }

  Coordinate kv(size_t row) const {
    return unflatten(row, keys, kv_heads);
  }

  Status check_query(const Tensor& tensor, Access access = Access::input) const {
    return require_shape(tensor, query_rows(), width, access);
  }

  Status check_key(const Tensor& tensor, Access access = Access::input) const {
    return require_shape(tensor, kv_rows(), width, access);
  }

  Status check_value(const Tensor& tensor, Access access = Access::input) const {
    return require_shape(tensor, kv_rows(), values, access);
  }

  Status check_output(const Tensor& tensor, Access access = Access::input) const {
    return require_shape(tensor, query_rows(), values, access);
  }

private:
  size_t flatten(Coordinate index, size_t tokens, size_t channels) const {
    if (order == Order::token_major) {
      return (index.batch * tokens + index.token) * channels + index.head;
    }
    return (index.batch * channels + index.head) * tokens + index.token;
  }

  Coordinate unflatten(size_t row, size_t tokens, size_t channels) const {
    if (order == Order::token_major) {
      return {row / channels / tokens, row / channels % tokens, row % channels};
    }
    return {row / tokens / channels, row % tokens, row / tokens % channels};
  }
};

/// Ragged sequences occupy the leading rows of a fixed-size slot. Query
/// and key origins are absolute positions for masks, ALiBi and RoPE.
struct Sequence {
  uint32_t queries = 0;
  uint32_t keys = 0;
  uint32_t query_origin = 0;
  uint32_t key_origin = 0;

  Status check(const Geometry& grid) const {
    if (queries > grid.queries || keys > grid.keys) {
      return Status::invalid_shape;
    }
    if ((queries && queries - 1 > UINT32_MAX - query_origin)
        || (keys && keys - 1 > UINT32_MAX - key_origin)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  uint32_t query_position(size_t time) const {
    return query_origin + static_cast<uint32_t>(time);
  }

  uint32_t key_position(size_t time) const {
    return key_origin + static_cast<uint32_t>(time);
  }
};

struct Query {
  Coordinate index{};
  Sequence sequence;
  uint32_t row = 0;
  uint32_t position = 0;
  uint32_t kv_head = 0;

  bool active() const {
    return index.token < sequence.queries;
  }

  size_t kv_row(const Geometry& grid, size_t key) const {
    return grid.kv_row({index.batch, key, kv_head});
  }

  int64_t offset(size_t key) const {
    return static_cast<int64_t>(sequence.key_position(key)) - position;
  }
};

struct alignas(8) Batch {
  Geometry grid;
  Buffer limits;

  Status check() const {
    Status status = grid.check();
    return status == Status::ok ? records<Sequence>(limits, grid.batches, true) : status;
  }

  bool overlaps(Region region) const {
    return limits.region().overlaps(region);
  }

  Status get(size_t slot, Sequence& result) const {
    if (slot >= grid.batches) {
      return Status::invalid_argument;
    }
    Sequence sequence{grid.queries, grid.keys};
    if (!limits.absent()) {
      sequence = limits.as<const Sequence>()[slot];
      Status status = sequence.check(grid);
      if (status != Status::ok) {
        return status;
      }
    }
    result = sequence;
    return Status::ok;
  }

  Status query(size_t row, Query& result) const {
    if (row >= grid.query_rows()) {
      return Status::invalid_argument;
    }
    Query query;
    query.index = grid.query(row);
    query.row = static_cast<uint32_t>(row);
    query.kv_head = static_cast<uint32_t>(grid.kv_head(query.index.head));
    Status status = get(query.index.batch, query.sequence);
    if (status != Status::ok) {
      return status;
    }
    if (query.active()) {
      query.position = query.sequence.query_position(query.index.token);
    }
    result = query;
    return Status::ok;
  }
};

/// Describe a channel strip to accumulate in registers. The strip starts
/// on a packed output boundary even if its input is column-major.
struct Strip {
  size_t first;
  size_t count;

  Status check(size_t width) const {
    if (first >= width || !count || count > width - first || count > tensor::chunk_width) {
      return Status::invalid_shape;
    }
    return Status::ok;
  }
};

inline Status row_output(const Tensor& tensor, size_t rows, size_t width) {
  if (tensor.layout != Layout::row_major) {
    return Status::invalid_layout;
  }
  return require_shape(tensor, rows, width, Access::writable);
}

static_assert(sizeof(Geometry) == 32 && sizeof(Sequence) == 16 && sizeof(Batch) == 48);

} // namespace aigpu::flash

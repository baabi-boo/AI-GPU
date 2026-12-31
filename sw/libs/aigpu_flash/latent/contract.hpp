// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../paged/read.hpp"

namespace aigpu::flash::latent {

/// The external geometry is that of expanded attention. Each KV head
/// selects one projection matrix shared by its contiguous query group.
/// All projections consume the same normalized latent and positional
/// vectors for a given token.
struct alignas(8) Contract {
  Geometry grid;
  uint32_t rank = 0;
  uint32_t rotary = 0;

  Status check() const {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (!rank || !rotary || rotary >= grid.width) {
      return Status::invalid_shape;
    }
    if (rank > UINT32_MAX - rotary || content() > UINT32_MAX - grid.values
        || grid.kv_heads > UINT32_MAX / (content() + grid.values)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  size_t content() const {
    return grid.width - rotary;
  }

  size_t group_rows() const {
    return content() + grid.values;
  }

  size_t projection_rows() const {
    return grid.kv_heads * group_rows();
  }

  size_t projection_row(size_t group, bool value, size_t channel) const {
    return group * group_rows() + (value ? content() : 0) + channel;
  }

  size_t tokens() const {
    return static_cast<size_t>(grid.batches) * grid.keys;
  }

  Geometry compact() const {
    Geometry result = grid;
    result.kv_heads = 1;
    result.width = rank + rotary;
    result.values = rank;
    return result;
  }

  Geometry storage() const {
    Geometry result = grid;
    result.kv_heads = 1;
    result.width = rank;
    result.values = rotary;
    return result;
  }

  Status weights(const Tensor& tensor, Access access = Access::input) const {
    Status status = check();
    return status == Status::ok ? require_shape(tensor, projection_rows(), rank, access) : status;
  }

  bool matches(const Geometry& other) const {
    return grid.batches == other.batches && grid.queries == other.queries
        && grid.keys == other.keys && grid.order == other.order && grid.heads == other.heads
        && grid.kv_heads == other.kv_heads && grid.width == other.width && grid.values == other.values;
  }

  /// Rotary features are a subrange of the positional suffix. Already
  /// rotated inputs can omit the table entirely.
  Status absorb(const Rules& input, Rules& output) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (!matches(input.grid())) {
      return Status::invalid_shape;
    }
    Rules result = input;
    result.batch.grid = compact();
    if (!input.rotary.absent()) {
      if (input.rotary.first_feature < content()) {
        return Status::invalid_shape;
      }
      result.rotary.first_feature = rank + (input.rotary.first_feature - content());
    }
    status = result.check();
    if (status == Status::ok) {
      output = result;
    }
    return status;
  }
};

/// One physical row per token. In the dense case this is a B×K array.
/// Paged rows follow the same lease and offset contract as paged KV.
struct alignas(8) Cache {
  Tensor latent;
  Tensor positions;
  paged::Table table;

  bool paged() const {
    return table.epoch != 0;
  }

  size_t rows(const Geometry& grid) const {
    return paged() ? table.pool.rows() : static_cast<size_t>(grid.batches) * grid.keys;
  }

  paged::Pair pair() const {
    return {latent, positions};
  }

  Status check(const Geometry& storage) const {
    Status status = storage.check();
    if (status != Status::ok) {
      return status;
    }
    if (storage.kv_heads != 1) {
      return Status::invalid_shape;
    }
    if (paged()) {
      status = table.check(storage);
      if (status != Status::ok) {
        return status;
      }
    } else if (!empty_table()) {
      return Status::invalid_argument;
    }
    return pair().check(rows(storage), storage.width, storage.values, Access::input, paged());
  }

  bool overlaps(Region region) const {
    return latent.overlaps(region) || positions.overlaps(region) || table.overlaps(region);
  }

  Status resolve(const Geometry& grid, size_t batch, size_t length, size_t key,
                 size_t& physical) const {
    if (batch >= grid.batches || length > grid.keys || key >= length) {
      return Status::invalid_argument;
    }
    if (!paged()) {
      physical = batch * grid.keys + key;
      return Status::ok;
    }
    paged::Mapping source;
    Status status = table.select(batch, length, source);
    return status == Status::ok ? source.resolve(key, physical) : status;
  }

private:
  bool empty_table() const {
    const auto& pool = table.pool;
    return !pool.pages && !pool.tokens && !pool.heads && pool.order == Order::token_major
        && !pool.reserved[0] && !pool.reserved[1] && !pool.reserved[2]
        && table.entries.absent() && table.leases.absent() && table.offsets.absent()
        && !table.epoch && !table.stride && !table.reserved;
  }
};

struct alignas(8) Input {
  Rules rules;
  Tensor queries;
  Tensor projection;
  Cache cache;

  Contract contract() const {
    return {rules.grid(), cache.latent.cols, cache.positions.cols};
  }

  Status check() const {
    Contract spec = contract();
    Rules compact;
    Status status = spec.absorb(rules, compact);
    if (status != Status::ok) {
      return status;
    }
    status = spec.grid.check_query(queries);
    if (status != Status::ok) {
      return status;
    }
    status = spec.weights(projection);
    if (status != Status::ok) {
      return status;
    }
    return cache.check(spec.storage());
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || queries.overlaps(region)
        || projection.overlaps(region) || cache.overlaps(region);
  }
};

/// One output row for each query and an optional normalizer record.
/// The two auxiliary tensors live for the entire forward and potentially
/// through its pullback. Both may use their own numerical specifications.
struct alignas(8) Intermediates {
  Tensor absorbed;
  Tensor hidden;

  Status check(const Contract& spec) const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    auto geometry = spec.compact();
    status = geometry.check_query(absorbed, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = row_output(hidden, geometry.query_rows(), geometry.values);
    if (status != Status::ok) {
      return status;
    }
    return absorbed.overlaps(hidden) ? Status::overlap : Status::ok;
  }

  bool overlaps(Region region) const {
    return absorbed.overlaps(region) || hidden.overlaps(region);
  }
};

static_assert(sizeof(Contract) == 40 && sizeof(Cache) == 208 && sizeof(Input) == 696);

} // namespace aigpu::flash::latent

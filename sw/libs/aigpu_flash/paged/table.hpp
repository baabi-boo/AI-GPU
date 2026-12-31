// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../geometry.hpp"

namespace aigpu::flash::paged {

/// A physical page contains a fixed number of complete KV tokens. Both
/// token-major and head-major pages keep each feature vector contiguous.
struct alignas(8) Pool {
  uint32_t pages = 0;
  uint32_t tokens = 0;
  uint32_t heads = 0;
  Order order = Order::token_major;
  uint8_t reserved[3]{};

  Status check() const {
    if (reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    if (order != Order::token_major && order != Order::head_major) {
      return Status::invalid_layout;
    }
    if (!pages || !tokens || !heads) {
      return Status::invalid_shape;
    }
    return pages > UINT32_MAX / tokens / heads ? Status::overflow : Status::ok;
  }

  Status check(const Geometry& grid) const {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    return heads == grid.kv_heads ? check() : Status::invalid_shape;
  }

  size_t slots() const {
    return static_cast<size_t>(pages) * tokens;
  }

  size_t rows() const {
    return slots() * heads;
  }

  size_t row(size_t slot, size_t head) const {
    if (order == Order::token_major) {
      return slot * heads + head;
    }
    size_t page = slot / tokens;
    size_t inner = slot % tokens;
    return (page * heads + head) * tokens + inner;
  }

  size_t slot(size_t row) const {
    if (order == Order::token_major) {
      return row / heads;
    }
    return row / tokens / heads * tokens + row % tokens;
  }

  size_t head(size_t row) const {
    return order == Order::token_major ? row % heads : row / tokens % heads;
  }

  size_t blocks(size_t keys, size_t offset) const {
    if (!keys || !tokens) {
      return 0;
    }
    return static_cast<size_t>(1 + (static_cast<uint64_t>(keys) + offset - 1) / tokens);
  }

  /// Space for any possible first offset, including a retained suffix
  /// of a previous first page after sliding the context window.
  size_t stride(const Geometry& grid) const {
    return tokens ? blocks(grid.keys, tokens - 1) : 0;
  }

  bool same(const Pool& other) const {
    return pages == other.pages && tokens == other.tokens && heads == other.heads
        && order == other.order;
  }
};

/// Lease generations never wrap during a pool lifetime. Zero owners
/// marks a page free, regardless of the generation it last held.
struct alignas(8) Lease {
  uint64_t generation = 0;
  uint32_t owners = 0;
  uint32_t reserved = 0;

  Status check(uint64_t epoch) const {
    if (reserved || (owners && !generation) || generation > epoch) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status require(uint64_t expected) const {
    if (!owners || !generation) {
      return Status::incomplete;
    }
    if (reserved) {
      return Status::malformed;
    }
    return generation == expected ? Status::ok : Status::wrong_order;
  }
};

/// Generation zero identifies canonical padding. An active entry is
/// valid only while its page retains exactly that lease generation.
struct alignas(8) Entry {
  uint64_t generation = 0;
  uint32_t page = 0;
  uint32_t reserved = 0;

  bool empty() const {
    return !generation && !page && !reserved;
  }

  Status check(Pool pool, uint64_t epoch, Span<const Lease> pages) const {
    if (reserved || page >= pool.pages || generation > epoch) {
      return Status::malformed;
    }
    if (!generation) {
      return Status::incomplete;
    }
    if (!pages.data || page >= pages.size) {
      return Status::insufficient_storage;
    }
    return pages[page].require(generation);
  }
};

struct Mapping {
  Pool pool;
  Span<const Entry> blocks;
  Span<const Lease> leases;
  uint64_t epoch = 0;
  uint32_t length = 0;
  uint32_t offset = 0;

  /// Resolve the physical token address, checking its lease before
  /// returning any data to a caller.
  Status resolve(size_t key, size_t& slot) const {
    if (key >= length || !pool.tokens) {
      return Status::invalid_argument;
    }
    uint64_t coordinate = static_cast<uint64_t>(key) + offset;
    size_t block = static_cast<size_t>(coordinate / pool.tokens);
    if (block >= blocks.size || !blocks.data) {
      return Status::insufficient_storage;
    }
    const Entry& entry = blocks[block];
    Status status = entry.check(pool, epoch, leases);
    if (status == Status::ok) {
      slot = static_cast<size_t>(entry.page) * pool.tokens + coordinate % pool.tokens;
    }
    return status;
  }

  Status row(size_t key, size_t head, size_t& result) const {
    if (head >= pool.heads) {
      return Status::invalid_argument;
    }
    size_t slot;
    Status status = resolve(key, slot);
    if (status == Status::ok) {
      result = pool.row(slot, head);
    }
    return status;
  }

  Status validate() const {
    size_t used = pool.blocks(length, offset);
    if (used > blocks.size) {
      return Status::insufficient_storage;
    }
    for (size_t i = 0; i < used; ++i) {
      Status status = blocks[i].check(pool, epoch, leases);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = used; i < blocks.size; ++i) {
      if (!blocks[i].empty()) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }
};

/// One dense row of page entries per sequence. The table stride need
/// only cover the entries in use, allowing compact exports on decode.
struct alignas(8) Table {
  Pool pool;
  Buffer entries;
  Buffer leases;
  Buffer offsets;
  uint64_t epoch = 0;
  uint32_t stride = 0;
  uint32_t reserved = 0;

  struct Size {
    size_t entries;
    size_t leases;
    size_t offsets;
    size_t total;
  };

  static Status capacity(const Geometry& grid, Pool pool, uint32_t stride, bool with_offsets,
                         Size& output) {
    Status status = pool.check(grid);
    if (status != Status::ok) {
      return status;
    }
    if (!stride) {
      return Status::invalid_shape;
    }
    size_t slots;
    Size size{};
    if (!kernels::checked_mul(grid.batches, stride, slots)
        || !kernels::checked_mul(slots, sizeof(Entry), size.entries)
        || !kernels::checked_mul(pool.pages, sizeof(Lease), size.leases)
        || (with_offsets && !kernels::checked_mul(grid.batches, sizeof(uint32_t), size.offsets))
        || !kernels::checked_add(size.entries, size.leases, size.total)
        || !kernels::checked_add(size.total, size.offsets, size.total)
        || size.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = size;
    return Status::ok;
  }

  Status check(const Geometry& grid) const {
    if (reserved || !epoch) {
      return Status::invalid_argument;
    }
    Size bytes;
    Status status = capacity(grid, pool, stride, !offsets.absent(), bytes);
    if (status != Status::ok) {
      return status;
    }
    status = entries.check(bytes.entries, alignof(Entry));
    if (status != Status::ok) {
      return status;
    }
    status = leases.check(bytes.leases, alignof(Lease));
    if (status != Status::ok) {
      return status;
    }
    status = offsets.check(bytes.offsets, alignof(uint32_t));
    if (status != Status::ok) {
      return status;
    }
    if (entries.region().overlaps(leases.region()) || entries.region().overlaps(offsets.region())
        || leases.region().overlaps(offsets.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  bool overlaps(Region region) const {
    return entries.region().overlaps(region) || leases.region().overlaps(region)
        || offsets.region().overlaps(region);
  }

  /// Use after check(grid). Metadata is immutable for an entire launch.
  Status select(size_t batch, size_t length, Mapping& output) const {
    if (length > UINT32_MAX || !stride) {
      return Status::invalid_shape;
    }
    auto blocks = entries.as<const Entry>();
    if (batch >= blocks.size / stride) {
      return Status::insufficient_storage;
    }
    uint32_t offset = 0;
    if (!offsets.absent()) {
      auto heads = offsets.as<const uint32_t>();
      if (batch >= heads.size) {
        return Status::insufficient_storage;
      }
      offset = heads[batch];
      if (offset >= pool.tokens || (!length && offset)) {
        return Status::malformed;
      }
    }
    if (pool.blocks(length, offset) > stride) {
      return Status::insufficient_storage;
    }
    output = {pool, blocks.slice(batch * stride, stride), leases.as<const Lease>(), epoch,
              static_cast<uint32_t>(length), offset};
    return Status::ok;
  }

  Status row(const Query& query, size_t key, size_t& output) const {
    Mapping mapping;
    Status status = select(query.index.batch, query.sequence.keys, mapping);
    return status == Status::ok ? mapping.row(key, query.kv_head, output) : status;
  }
};

/// Verify all used and padding entries, including those hidden by masks.
/// A table may describe a subset of the pool's live references.
struct alignas(8) Validate {
  Batch batch;
  Table table;

  Status check() const {
    Status status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    if (table.overlaps(batch.limits.region())) {
      return Status::overlap;
    }
    return table.check(batch.grid);
  }

  size_t tasks() const {
    return kernels::maximum(table.pool.pages, batch.grid.batches);
  }

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return table.overlaps(region) || batch.overlaps(region);
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    Interval range;
    Status status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = range.begin; i < range.end; ++i) {
      if (i < table.pool.pages) {
        status = table.leases.as<const Lease>()[i].check(table.epoch);
        if (status != Status::ok) {
          return status;
        }
      }
      if (i < batch.grid.batches) {
        Sequence sequence;
        status = batch.get(i, sequence);
        if (status != Status::ok) {
          return status;
        }
        Mapping mapping;
        status = table.select(i, sequence.keys, mapping);
        if (status != Status::ok) {
          return status;
        }
        status = mapping.validate();
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

using ValidateLaunch = tensor::Launch<Validate>;

static_assert(sizeof(Pool) == 16 && sizeof(Lease) == 16 && sizeof(Entry) == 16);
static_assert(sizeof(Table) == 80 && sizeof(ValidateLaunch) == 168);

} // namespace aigpu::flash::paged

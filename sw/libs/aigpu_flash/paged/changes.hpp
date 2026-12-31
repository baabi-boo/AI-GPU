// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "write.hpp"

namespace aigpu::flash::paged {

/// Share preserves old physical alignment and shares all pages with no
/// new tokens. Compact copies the entire retained interval to a fresh
/// zero-offset range. Either mode keeps old active bytes immutable.
enum class Retention : uint8_t { share, compact };

struct Change {
  static constexpr uint32_t unused = UINT32_MAX;

  uint32_t source = unused;
  uint32_t skip = 0;
  uint32_t keep = 0;
  uint32_t append = 0;
  uint32_t key_origin = 0;
  uint32_t queries = 0;
  uint32_t query_origin = 0;
  Retention retention = Retention::share;

  /// A new stream can be a decode with externally supplied keys, a
  /// prefill, or a slot with no queries yet.
  static Status fresh(uint32_t keys, uint32_t queries, uint32_t origin, Change& output) {
    if (queries > keys) {
      return Status::invalid_shape;
    }
    if (keys && keys - 1 > UINT32_MAX - origin) {
      return Status::overflow;
    }
    Change next;
    next.append = keys;
    next.key_origin = origin;
    next.queries = queries;
    next.query_origin = queries ? origin + (keys - queries) : 0;
    output = next;
    return Status::ok;
  }

  /// Retain a suffix and query the last query_count tokens of the new
  /// sequence, including any newly appended tokens.
  static Status suffix(uint32_t source, Sequence existing, uint32_t retained,
                       uint32_t incoming, uint32_t query_count, Change& output,
                       Retention policy = Retention::share) {
    if (source == unused || retained > existing.keys
        || (policy != Retention::share && policy != Retention::compact)) {
      return Status::invalid_argument;
    }
    uint32_t skip = existing.keys - retained;
    if (skip > UINT32_MAX - existing.key_origin || incoming > UINT32_MAX - retained) {
      return Status::overflow;
    }
    Change next;
    Status status = fresh(retained + incoming, query_count, existing.key_origin + skip, next);
    if (status != Status::ok) {
      return status;
    }
    if (retained) {
      next.source = source;
      next.skip = skip;
      next.keep = retained;
      next.append = incoming;
      next.retention = policy;
    }
    output = next;
    return Status::ok;
  }

  Status sequence(const Geometry& grid, Sequence& output) const {
    if (retention != Retention::share && retention != Retention::compact) {
      return Status::unsupported;
    }
    if (keep) {
      if (source >= grid.batches) {
        return Status::invalid_argument;
      }
    } else if (source != unused || skip || retention != Retention::share) {
      return Status::invalid_argument;
    }
    if (append > UINT32_MAX - keep) {
      return Status::overflow;
    }
    Sequence next{queries, keep + append, query_origin, key_origin};
    Status status = next.check(grid);
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }
};

/// Plan one slot independently from every other slot. Shared pages
/// always form the leading part of the retained interval.
struct SlotPlan {
  Change change;
  Sequence sequence;
  uint32_t offset = 0;
  uint32_t first_block = 0;
  uint32_t shared = 0;
  uint32_t allocated = 0;
  uint32_t copied = 0;

  size_t blocks() const {
    return static_cast<size_t>(shared) + allocated;
  }

  size_t shared_tokens() const {
    return change.keep - copied;
  }

  size_t written() const {
    return static_cast<size_t>(copied) + change.append;
  }

  /// Inputs are descriptors validated once by the caller.
  static Status compute(Batch current, const Table& table, const Change& change, SlotPlan& output) {
    SlotPlan next;
    next.change = change;
    Status status = change.sequence(current.grid, next.sequence);
    if (status != Status::ok) {
      return status;
    }
    if (change.keep) {
      Sequence previous;
      status = current.get(change.source, previous);
      if (status != Status::ok) {
        return status;
      }
      if (change.skip >= previous.keys || change.keep > previous.keys - change.skip
          || change.key_origin != previous.key_position(change.skip)) {
        return Status::invalid_shape;
      }
      Mapping source;
      status = table.select(change.source, previous.keys, source);
      if (status != Status::ok) {
        return status;
      }
      if (change.retention == Retention::share) {
        uint64_t first = static_cast<uint64_t>(source.offset) + change.skip;
        next.offset = first % table.pool.tokens;
        next.first_block = first / table.pool.tokens;
        next.shared = table.pool.blocks(change.keep, next.offset);
        uint64_t stop = static_cast<uint64_t>(next.offset) + change.keep;
        uint32_t tail = stop % table.pool.tokens;
        if (change.append && tail) {
          --next.shared;
          next.copied = kernels::minimum(change.keep, tail);
        }
      } else {
        next.copied = change.keep;
      }
    }
    size_t blocks = table.pool.blocks(next.sequence.keys, next.offset);
    if (blocks > UINT32_MAX || blocks < next.shared) {
      return Status::overflow;
    }
    next.allocated = static_cast<uint32_t>(blocks - next.shared);
    output = next;
    return Status::ok;
  }
};

/// Exact page and transfer counts. Reclaimable old pages are not
/// available for reservations until the transaction commits.
struct Demand {
  uint64_t references = 0;
  uint64_t shared_pages = 0;
  uint64_t shared_tokens = 0;
  uint64_t new_pages = 0;
  uint64_t incoming = 0;
  uint64_t copies = 0;
  uint64_t available = 0;

  uint64_t shortfall() const {
    return new_pages > available ? new_pages - available : 0;
  }

  uint64_t writes() const {
    return incoming + copies;
  }

  uint64_t tokens() const {
    return writes() + shared_tokens;
  }

  Status check(const Pool& pool) const {
    Status status = pool.check();
    if (status != Status::ok) {
      return status;
    }
    if (available > pool.pages) {
      return Status::malformed;
    }
    if (copies > UINT64_MAX - incoming || shared_tokens > UINT64_MAX - writes()
        || shared_pages > UINT64_MAX - new_pages) {
      return Status::overflow;
    }
    if (shortfall()) {
      return Status::insufficient_storage;
    }
    if (writes() > pool.slots() || references > UINT32_MAX) {
      return Status::overflow;
    }
    if (writes() > new_pages * pool.tokens || references != shared_pages + new_pages) {
      return Status::malformed;
    }
    return Status::ok;
  }

  /// A complete calculation is returned on insufficient page capacity.
  /// Malformed source metadata leaves the destination unchanged.
  static Status measure(Batch current, const Table& table, Span<const Change> changes,
                        Demand& output) {
    Metrics ignored;
    Status status = tensor::run_host(Validate{current, table}, 1, ignored);
    if (status != Status::ok) {
      return status;
    }
    if (changes.size != current.grid.batches) {
      return Status::invalid_shape;
    }
    status = changes.check(changes.size);
    if (status != Status::ok) {
      return status;
    }
    Demand next;
    const auto& pool = table.pool;
    auto leases = table.leases.as<const Lease>();
    for (size_t i = 0; i < pool.pages; ++i) {
      next.available += !leases[i].owners;
    }
    for (size_t i = 0; i < changes.size; ++i) {
      SlotPlan plan;
      status = SlotPlan::compute(current, table, changes[i], plan);
      if (status != Status::ok) {
        return status;
      }
      next.references += plan.blocks();
      next.shared_pages += plan.shared;
      next.shared_tokens += plan.shared_tokens();
      next.new_pages += plan.allocated;
      next.incoming += plan.change.append;
      next.copies += plan.copied;
    }
    output = next;
    return next.check(pool);
  }
};

} // namespace aigpu::flash::paged

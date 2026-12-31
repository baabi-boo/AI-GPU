// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "changes.hpp"

#include <algorithm>
#include <new>
#include <stdexcept>
#include <utility>
#include <vector>

namespace aigpu::flash::paged {

/// Payload limits apply to one complete table and one list of pending
/// writes. Old and new tables coexist until publication.
struct Config {
  Geometry grid;
  Pool pool;
  size_t table_budget = SIZE_MAX;
  size_t schedule_budget = SIZE_MAX;

  struct Size {
    uint32_t stride;
    size_t sequences;
    Table::Size pages;
    size_t total;
  };

  Status describe(Size& output) const {
    Status status = pool.check(grid);
    if (status != Status::ok) {
      return status;
    }
    Size next{};
    size_t stride = pool.stride(grid);
    if (stride > UINT32_MAX) {
      return Status::overflow;
    }
    next.stride = static_cast<uint32_t>(stride);
    status = Table::capacity(grid, pool, next.stride, true, next.pages);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::checked_mul(grid.batches, sizeof(Sequence), next.sequences)
        || !kernels::checked_add(next.pages.total, next.sequences, next.total)
        || next.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = next;
    return next.total > table_budget ? Status::insufficient_storage : Status::ok;
  }

  Status schedule_bytes(const Demand& demand, size_t& output) const {
    Status status = pool.check(grid);
    if (status != Status::ok) {
      return status;
    }
    status = demand.check(pool);
    if (status != Status::ok) {
      return status;
    }
    if (!demand.writes()) {
      output = 0;
      return Status::ok;
    }
    size_t leases;
    size_t moves;
    size_t total;
    if (!kernels::checked_mul(pool.pages, sizeof(Lease), leases)
        || !kernels::checked_mul(demand.writes(), sizeof(Move), moves)
        || !kernels::checked_add(leases, moves, total)
        || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = total;
    return total > schedule_budget ? Status::insufficient_storage : Status::ok;
  }
};

namespace detail {

template <typename T>
Buffer host_buffer(const std::vector<T>& values) {
  if (values.empty()) {
    return {};
  }
  return {reinterpret_cast<uintptr_t>(values.data()), values.size() * sizeof(T)};
}

template <typename Function>
Status allocate_checked(Function&& function) {
  try {
    return function();
  } catch (const std::bad_alloc&) {
    return Status::insufficient_storage;
  } catch (const std::length_error&) {
    return Status::overflow;
  }
}

} // namespace detail

/// The logical token count charges each reference. The physical token
/// count charges just the union of intervals, even for differently
/// cropped views of the same page.
struct Occupancy {
  uint64_t logical = 0;
  uint64_t physical = 0;
  uint64_t references = 0;
  uint64_t allocated = 0;
  uint64_t shared = 0;
  uint64_t free = 0;
  uint64_t slack = 0;
  uint32_t fanout = 0;

  uint64_t saved_tokens() const {
    return logical - physical;
  }

  uint64_t saved_pages() const {
    return references - allocated;
  }
};

class Transaction;

/// Host-owned, complete lease ledger. Public views borrow the arrays and
/// are immutable. A moved-from snapshot cannot be used to issue work.
class Snapshot {
public:
  Snapshot() = default;
  Snapshot(Snapshot&&) noexcept = default;
  Snapshot& operator=(Snapshot&&) noexcept = default;

  static Status empty(const Config& config, Snapshot& output) {
    Config::Size shape;
    Status status = config.describe(shape);
    if (status != Status::ok) {
      return status;
    }
    return detail::allocate_checked([&] {
      Snapshot next;
      next.config_ = config;
      next.epoch_ = 1;
      next.shape_ = shape;
      next.sequences_.resize(config.grid.batches);
      next.offsets_.resize(config.grid.batches);
      next.leases_.resize(config.pool.pages);
      next.entries_.resize(shape.pages.entries / sizeof(Entry));
      output = std::move(next);
      return Status::ok;
    });
  }

  bool active() const {
    return epoch_ && !sequences_.empty();
  }

  const Config& config() const & {
    return config_;
  }

  const Config& config() const && = delete;

  uint64_t epoch() const {
    return active() ? epoch_ : 0;
  }

  size_t bytes() const {
    return active() ? shape_.total : 0;
  }

  Batch batch() const & {
    return active() ? Batch{config_.grid, detail::host_buffer(sequences_)} : Batch{};
  }

  Batch batch() const && = delete;

  Table table() const & {
    if (!active()) {
      return {};
    }
    return {config_.pool, detail::host_buffer(entries_), detail::host_buffer(leases_),
            detail::host_buffer(offsets_), epoch_, shape_.stride};
  }

  Table table() const && = delete;

  Status lookup(size_t slot, Sequence& output) const {
    if (slot >= sequences_.size()) {
      return Status::invalid_argument;
    }
    output = sequences_[slot];
    return Status::ok;
  }

  Status map(size_t slot, Mapping& output) const & {
    if (slot >= sequences_.size()) {
      return Status::invalid_argument;
    }
    return table().select(slot, sequences_[slot].keys, output);
  }

  Status map(size_t, Mapping&) const && = delete;

  Status demand(Span<const Change> changes, Demand& output) const {
    if (!active()) {
      return Status::invalid_argument;
    }
    if (epoch_ == UINT64_MAX) {
      return Status::overflow;
    }
    Status status = Demand::measure(batch(), table(), changes, output);
    if (status != Status::ok) {
      return status;
    }
    size_t bytes;
    return config_.schedule_bytes(output, bytes);
  }

  /// An imported table covers a subset of a device pool, whereas this
  /// ledger must account for every lease, including released generations.
  Status validate() const {
    if (!active()) {
      return Status::invalid_argument;
    }
    Metrics metrics;
    Status status = tensor::run_host(Validate{batch(), table()}, 1, metrics);
    if (status != Status::ok) {
      return status;
    }
    return detail::allocate_checked([&] {
      std::vector<uint32_t> counts(leases_.size());
      for (const Entry& entry : entries_) {
        if (entry.generation) {
          if (counts[entry.page] == UINT32_MAX) {
            return Status::overflow;
          }
          ++counts[entry.page];
        }
      }
      for (size_t i = 0; i < counts.size(); ++i) {
        if (leases_[i].owners != counts[i]) {
          return Status::malformed;
        }
      }
      return Status::ok;
    });
  }

  Status occupancy(Occupancy& output) const {
    Status status = validate();
    if (status != Status::ok) {
      return status;
    }
    Occupancy next;
    for (const Lease& lease : leases_) {
      next.references += lease.owners;
      next.shared += lease.owners > 1;
      next.allocated += lease.owners != 0;
      next.free += !lease.owners;
      next.fanout = kernels::maximum(lease.owners, next.fanout);
    }
    status = detail::allocate_checked([&] {
      std::vector<Interval> live;
      live.reserve(next.references);
      for (size_t slot = 0; slot < sequences_.size(); ++slot) {
        collect(slot, live);
        next.logical += sequences_[slot].keys;
      }
      if (live.size() != next.references) {
        return Status::malformed;
      }
      std::sort(live.begin(), live.end(), [](Interval a, Interval b) {
        return a.begin < b.begin;
      });
      size_t end = 0;
      for (Interval range : live) {
        if (range.end > end) {
          next.physical += range.end - kernels::maximum(range.begin, end);
          end = range.end;
        }
      }
      return Status::ok;
    });
    if (status != Status::ok) {
      return status;
    }
    next.slack = next.allocated * config_.pool.tokens - next.physical;
    output = next;
    return Status::ok;
  }

private:
  friend class Transaction;

  Config config_;
  Config::Size shape_{};
  uint64_t epoch_ = 0;
  std::vector<Sequence> sequences_;
  std::vector<uint32_t> offsets_;
  std::vector<Lease> leases_;
  std::vector<Entry> entries_;

  void collect(size_t slot, std::vector<Interval>& live) const {
    size_t remaining = sequences_[slot].keys;
    size_t offset = offsets_[slot];
    size_t width = config_.pool.tokens;
    size_t base = slot * shape_.stride;
    for (size_t i = 0; remaining; ++i) {
      size_t count = kernels::minimum(remaining, width - offset);
      size_t first = entries_[base + i].page * width + offset;
      live.push_back({first, first + count});
      remaining -= count;
      offset = 0;
    }
  }
};

} // namespace aigpu::flash::paged

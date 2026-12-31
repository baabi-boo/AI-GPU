// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "catalog.hpp"

namespace aigpu::flash::paged {

/// Staged replacement of every batch slot. Each new slot may select a
/// different range of any old slot, supporting both forks and pruning.
/// New physical pages are allocated in increasing order from the set
/// that was already free when the transaction began.
class Transaction {
public:
  Transaction() = default;
  Transaction(Transaction&&) noexcept = default;
  Transaction& operator=(Transaction&&) noexcept = default;

  static Status prepare(const Snapshot& current, Span<const Change> changes, Transaction& output,
                        uint64_t epoch = 0) {
    if (epoch && epoch <= current.epoch()) {
      return Status::wrong_order;
    }
    Transaction next;
    Status status = current.demand(changes, next.demand_);
    if (status != Status::ok) {
      return status;
    }
    status = Snapshot::empty(current.config(), next.future_);
    if (status != Status::ok) {
      return status;
    }
    next.future_.epoch_ = epoch ? epoch : current.epoch_ + 1;
    status = detail::allocate_checked([&] {
      return next.build(current, changes);
    });
    if (status != Status::ok) {
      return status;
    }
    output = std::move(next);
    return Status::ok;
  }

  const Snapshot& future() const & {
    return future_;
  }

  const Snapshot& future() const && = delete;

  Demand demand() const {
    return demand_;
  }

  /// An empty schedule means every retained page can already be read
  /// directly. That transaction requires only metadata publication.
  Schedule schedule() const & {
    if (!future_.active() || moves_.empty()) {
      return {};
    }
    return {future_.config_.pool, detail::host_buffer(staged_), detail::host_buffer(moves_),
            future_.epoch_, static_cast<uint32_t>(moves_.size()),
            static_cast<uint32_t>(demand_.incoming)};
  }

  Schedule schedule() const && = delete;

  /// The caller must first complete all writes. Taking the future
  /// invalidates the schedule and the old table must stop serving reads.
  Snapshot take() && {
    return std::move(future_);
  }

private:
  Snapshot future_;
  Demand demand_;
  std::vector<Lease> staged_;
  std::vector<Move> moves_;
  size_t cursor_ = 0;
  uint32_t incoming_ = 0;

  Status build(const Snapshot& current, Span<const Change> changes) {
    if (demand_.writes()) {
      staged_ = current.leases_;
      moves_.reserve(demand_.writes());
    }
    for (size_t i = 0; i < current.leases_.size(); ++i) {
      future_.leases_[i].generation = current.leases_[i].generation;
    }
    for (size_t i = 0; i < changes.size; ++i) {
      SlotPlan plan;
      Status status = SlotPlan::compute(current.batch(), current.table(), changes[i], plan);
      if (status != Status::ok) {
        return status;
      }
      status = build_slot(current, i, plan);
      if (status != Status::ok) {
        return status;
      }
    }
    if (moves_.size() != demand_.writes() || incoming_ != demand_.incoming) {
      return Status::incomplete;
    }
    Status status = future_.validate();
    if (status != Status::ok || moves_.empty()) {
      return status;
    }
    return schedule().validate();
  }

  Status build_slot(const Snapshot& current, size_t slot, const SlotPlan& plan) {
    if (plan.blocks() > future_.shape_.stride) {
      return Status::insufficient_storage;
    }
    future_.sequences_[slot] = plan.sequence;
    future_.offsets_[slot] = plan.offset;
    size_t base = slot * future_.shape_.stride;
    Mapping origin;
    if (plan.change.keep) {
      Status status = current.map(plan.change.source, origin);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = 0; i < plan.shared; ++i) {
      Status status = share(origin, plan.first_block + i, future_.entries_[base + i]);
      if (status != Status::ok) {
        return status;
      }
    }
    for (size_t i = plan.shared; i < plan.blocks(); ++i) {
      Status status = reserve(future_.entries_[base + i]);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!plan.written()) {
      return Status::ok;
    }
    Mapping destination;
    Status status = future_.map(slot, destination);
    if (status != Status::ok) {
      return status;
    }
    return schedule_writes(plan, origin, destination);
  }

  Status share(const Mapping& source, size_t index, Entry& destination) {
    if (index >= source.blocks.size) {
      return Status::insufficient_storage;
    }
    const Entry& old = source.blocks[index];
    Status status = old.check(source.pool, source.epoch, source.leases);
    if (status != Status::ok) {
      return status;
    }
    Lease& lease = future_.leases_[old.page];
    if (lease.generation != old.generation) {
      return Status::wrong_order;
    }
    if (lease.owners == UINT32_MAX) {
      return Status::overflow;
    }
    ++lease.owners;
    destination = old;
    return Status::ok;
  }

  Status reserve(Entry& destination) {
    while (cursor_ < staged_.size() && staged_[cursor_].owners) {
      ++cursor_;
    }
    if (cursor_ == staged_.size()) {
      return Status::insufficient_storage;
    }
    auto index = static_cast<uint32_t>(cursor_++);
    if (future_.leases_[index].owners) {
      return Status::overlap;
    }
    staged_[index] = {future_.epoch_, 1};
    future_.leases_[index] = staged_[index];
    destination = {future_.epoch_, index};
    return Status::ok;
  }

  Status schedule_writes(const SlotPlan& plan, const Mapping& origin, const Mapping& destination) {
    for (size_t i = plan.shared_tokens(); i < plan.sequence.keys; ++i) {
      size_t target;
      Status status = destination.resolve(i, target);
      if (status != Status::ok) {
        return status;
      }
      Move move;
      move.destination = static_cast<uint32_t>(target);
      if (i < plan.change.keep) {
        size_t source;
        status = origin.resolve(plan.change.skip + i, source);
        if (status != Status::ok) {
          return status;
        }
        move.source = static_cast<uint32_t>(source);
        move.generation = origin.leases[source / origin.pool.tokens].generation;
      } else {
        if (incoming_ >= demand_.incoming) {
          return Status::overflow;
        }
        move.source = incoming_++;
      }
      moves_.push_back(move);
    }
    return Status::ok;
  }
};

} // namespace aigpu::flash::paged

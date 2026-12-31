// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "transaction.hpp"
#include "../training.hpp"

namespace aigpu::flash::paged {

/// Either the published view or a staged successor. All views borrow
/// physical buffers until the next session mutation. A generation names
/// the state within one session, including discarded proposals.
struct View {
  Batch batch;
  Table table;
  Pair cache;

  Status check() const {
    Status status = Validate{batch, table}.check();
    return status == Status::ok ? cache.check(batch.grid, table.pool) : status;
  }

  Gather gather(Pair output) const {
    return {batch, table, cache, output};
  }

  Source source(Tensor queries, Mask mask = {}, Scoring scoring = {}, Rotary rotary = {},
                Dropout dropout = {}) const {
    Rules policy{batch, mask, dropout, scoring, rotary, table.epoch};
    return {policy, table, queries, cache};
  }

  PagedAttention attention(Tensor queries, Tensor output, Mask mask = {}, Scoring scoring = {},
                           Rotary rotary = {}, Buffer state = {}, Dropout dropout = {}) const {
    return {source(queries, mask, scoring, rotary, dropout), output, state};
  }
};

/// Host execution is selected explicitly. No runtime or device allocation
/// is required for this backend.
class Local {
public:
  struct Mirror {};

  explicit Local(size_t workers = 1)
      : host_{workers} {}

  Status mirror(const Snapshot& snapshot, Mirror&) const {
    if (!host_.workers || host_.workers > UINT32_MAX) {
      return Status::invalid_argument;
    }
    return snapshot.validate();
  }

  View view(const Snapshot& snapshot, const Mirror&, Pair data) const {
    return {snapshot.batch(), snapshot.table(), data};
  }

  Status apply(const Apply& operation, Metrics& metrics) const {
    return run(operation, metrics);
  }

  template <typename Operation>
  Status run(const Operation& operation, Metrics& metrics) const {
    return host_.run(operation, metrics);
  }

private:
  Host host_;
};

struct Update {
  uint64_t epoch = 0;
  Demand demand;
  Metrics metrics;
  size_t metadata_bytes = 0;
  size_t schedule_bytes = 0;
};

/// A serialized KV session. Keys and values borrow writable tensors for
/// the session lifetime. Staging never modifies an allocated page, so a
/// failed update or a discarded speculation leaves all active KV intact.
/// Keep the transport and cache in the same address space.
template <typename Backend>
class Session {
public:
  Session() = default;
  Session(Session&&) noexcept = default;
  Session& operator=(Session&&) noexcept = default;

  static Status open(Backend backend, const Config& config, Pair cache, Session& output) {
    Status status = cache.check(config.grid, config.pool, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    Session next;
    next.backend_ = std::move(backend);
    next.cache_ = cache;
    status = Snapshot::empty(config, next.active_.snapshot);
    if (status != Status::ok) {
      return status;
    }
    status = detail::allocate_checked([&] {
      return next.backend_.mirror(next.active_.snapshot, next.active_.mirror);
    });
    if (status != Status::ok) {
      return status;
    }
    next.epoch_ = next.active_.snapshot.epoch();
    output = std::move(next);
    return Status::ok;
  }

  const Backend& backend() const & {
    return backend_;
  }

  const Backend& backend() const && = delete;

  const Snapshot& current() const & {
    return active_.snapshot;
  }

  const Snapshot& current() const && = delete;

  const Snapshot& preview() const & {
    return pending_.snapshot;
  }

  const Snapshot& preview() const && = delete;

  bool staged() const {
    return pending_.snapshot.active();
  }

  View view(bool proposal = false) const & {
    const State& selected = proposal ? pending_ : active_;
    if (!selected.snapshot.active()) {
      return {};
    }
    return backend_.view(selected.snapshot, selected.mirror, cache_.input());
  }

  View view(bool = false) const && = delete;

  Status demand(Span<const Change> changes, Demand& output) const {
    if (staged()) {
      return Status::wrong_order;
    }
    if (epoch_ == UINT64_MAX) {
      return Status::overflow;
    }
    return current().demand(changes, output);
  }

  /// Upload and check prospective metadata first. A metadata-only fork
  /// or prune does not require a write launch.
  Status stage(Span<const Change> changes, Pair incoming, Update& output) {
    if (staged()) {
      return Status::wrong_order;
    }
    return prepare(active_.snapshot, changes, incoming, output, false);
  }

  /// Select a subset of the proposed tokens, including reordering or
  /// forking slots. Pruning may share any retained interval but cannot
  /// reclaim or overwrite any pages from the still-active state.
  Status prune(Span<const Change> changes, Update& output) {
    if (!staged()) {
      return Status::wrong_order;
    }
    return prepare(pending_.snapshot, changes, {}, output, true);
  }

  /// Decide a particular proposal. A stale completion cannot publish
  /// or cancel a different proposal.
  Status commit(uint64_t expected) {
    if (!expected || expected != preview().epoch()) {
      return Status::wrong_order;
    }
    active_ = std::move(pending_);
    pending_ = {};
    return Status::ok;
  }

  Status cancel(uint64_t expected) {
    if (!expected || expected != preview().epoch()) {
      return Status::wrong_order;
    }
    pending_ = {};
    return Status::ok;
  }

  Status update(Span<const Change> changes, Pair incoming, Update& output) {
    Status status = stage(changes, incoming, output);
    return status == Status::ok ? commit(output.epoch) : status;
  }

  Status validate(bool proposal = false) {
    const Snapshot& snapshot = proposal ? preview() : current();
    Status status = snapshot.validate();
    if (status != Status::ok) {
      return status;
    }
    View selected = view(proposal);
    Metrics ignored;
    return backend_.run(Validate{selected.batch, selected.table}, ignored);
  }

  Status gather(Pair output, Metrics& metrics, bool proposal = false) {
    View selected = view(proposal);
    if (!selected.table.epoch) {
      return Status::wrong_order;
    }
    return backend_.run(selected.gather(output), metrics);
  }

  Report attend(Tensor queries, Tensor output, Mask mask = {}, Scoring scoring = {},
                Rotary rotary = {}, Buffer state = {}, const Partitions* split = nullptr,
                bool proposal = false) {
    View selected = view(proposal);
    if (!selected.table.epoch) {
      Report failed;
      failed.status = Status::wrong_order;
      return failed;
    }
    return forward(backend_, selected.attention(queries, output, mask, scoring, rotary, state), split);
  }

private:
  struct State {
    Snapshot snapshot;
    typename Backend::Mirror mirror;
  };

  State active_;
  State pending_;
  Pair cache_;
  Backend backend_;
  uint64_t epoch_ = 0;

  Status prepare(const Snapshot& base, Span<const Change> changes, Pair incoming,
                 Update& output, bool prune_only) {
    if (!base.active()) {
      return Status::invalid_argument;
    }
    if (epoch_ == UINT64_MAX) {
      return Status::overflow;
    }
    Transaction transaction;
    Status status = Transaction::prepare(base, changes, transaction, epoch_ + 1);
    if (status != Status::ok) {
      return status;
    }
    Update report;
    report.demand = transaction.demand();
    report.epoch = transaction.future().epoch();
    report.metadata_bytes = transaction.future().bytes();
    status = base.config().schedule_bytes(report.demand, report.schedule_bytes);
    if (status != Status::ok) {
      return status;
    }
    if (prune_only && report.demand.writes()) {
      return Status::invalid_argument;
    }
    Schedule schedule = transaction.schedule();
    Apply operation{schedule, incoming, cache_};
    if (schedule.count) {
      status = inputs(operation);
      if (status != Status::ok) {
        return status;
      }
    } else if (!incoming.absent()) {
      return Status::invalid_argument;
    }
    State next;
    status = detail::allocate_checked([&] {
      Status mirrored = backend_.mirror(transaction.future(), next.mirror);
      if (mirrored != Status::ok) {
        return mirrored;
      }
      if (schedule.count) {
        Status result = backend_.apply(operation, report.metrics);
        if (result != Status::ok) {
          return result;
        }
        if (operation.elements() != report.metrics.elements) {
          return Status::incomplete;
        }
      }
      return Status::ok;
    });
    if (status != Status::ok) {
      return status;
    }
    next.snapshot = std::move(transaction).take();
    pending_ = std::move(next);
    epoch_ = report.epoch;
    output = report;
    return Status::ok;
  }

  /// Schedule buffers are in host memory until backend.apply. The input
  /// and cache tensors already name their final address space.
  Status inputs(const Apply& operation) const {
    const auto& spec = operation.schedule;
    if (!spec.incoming) {
      return operation.incoming.absent() ? Status::ok : Status::invalid_argument;
    }
    const auto& grid = current().config().grid;
    size_t rows = static_cast<size_t>(spec.incoming) * spec.pool.heads;
    Status status = operation.incoming.check(rows, grid.width, grid.values, Access::input, false);
    if (status != Status::ok) {
      return status;
    }
    return cache_.overlaps(operation.incoming) ? Status::overlap : Status::ok;
  }
};

using HostCache = Session<Local>;

} // namespace aigpu::flash::paged

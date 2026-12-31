// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "runner.hpp"

namespace aigpu::flash::paged {

/// A checked layout for the read-only device metadata of one batch.
/// Keeping the sequence limits ahead of the optional table preserves
/// natural alignment without per-row padding.
struct MetadataLayout {
  size_t sequences = 0;
  size_t leases = 0;
  size_t entries = 0;
  size_t offsets = 0;
  size_t total = 0;

  static Status describe(const Geometry& grid, const Pool* pool, uint32_t stride,
                         bool offsets, MetadataLayout& output) {
    Status status = grid.check();
    if (status != Status::ok) {
      return status;
    }
    if (!pool && (stride || offsets)) {
      return Status::invalid_argument;
    }
    MetadataLayout next;
    if (!kernels::checked_mul(grid.batches, sizeof(Sequence), next.sequences)) {
      return Status::overflow;
    }
    next.total = next.sequences;
    if (pool) {
      Table::Size size;
      status = Table::capacity(grid, *pool, stride, offsets, size);
      if (status != Status::ok) {
        return status;
      }
      if (!kernels::checked_add(next.total, size.total, next.total)) {
        return Status::overflow;
      }
      next.leases = size.leases;
      next.entries = size.entries;
      next.offsets = size.offsets;
    }
    if (next.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = next;
    return Status::ok;
  }
};

/// A move-only device mirror. Upload checks the host metadata before
/// allocating. Descriptors borrow the mirror until its next replacement.
class Metadata {
public:
  Metadata() = default;
  Metadata(Metadata&&) noexcept = default;
  Metadata& operator=(Metadata&&) noexcept = default;

  static Outcome upload(const Engine& engine, Batch host, const Table* table, Metadata& result) {
    if (!engine.context().device || host.limits.absent()) {
      return {Status::invalid_argument, Stage::validate};
    }
    Status status = host.check();
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    if (table) {
      Metrics metrics;
      status = tensor::run_host(Validate{host, *table}, 1, metrics);
    } else {
      for (size_t i = 0; i < host.grid.batches && status == Status::ok; ++i) {
        Sequence sequence;
        status = host.get(i, sequence);
      }
    }
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    MetadataLayout layout;
    status = MetadataLayout::describe(host.grid, table ? &table->pool : nullptr,
                                      table ? table->stride : 0, table && !table->offsets.absent(),
                                      layout);
    if (status != Status::ok) {
      return {status, Stage::validate};
    }
    Metadata next;
    next.storage_ = std::make_unique<blas::wmma::detail::Allocation>();
    next.device_ = engine.context().device;
    Outcome outcome = next.storage_->allocate(engine.context(), layout.total);
    if (!outcome.success()) {
      return outcome;
    }
    size_t position = 0;
    auto send = [&](Buffer source, size_t count, Buffer& destination) {
      if (!outcome.success() || !count) {
        return;
      }
      Status bound = next.storage_->buffer().subrange(position, count, destination);
      if (bound != Status::ok) {
        outcome = {bound, Stage::upload};
        return;
      }
      outcome = next.storage_->write(engine.context(), position, source.as<const uint8_t>().data,
                                     count, Stage::upload);
      position += count;
    };
    next.batch_.grid = host.grid;
    send(host.limits, layout.sequences, next.batch_.limits);
    if (table) {
      next.table_.pool = table->pool;
      next.table_.epoch = table->epoch;
      next.table_.stride = table->stride;
      send(table->leases, layout.leases, next.table_.leases);
      send(table->entries, layout.entries, next.table_.entries);
      send(table->offsets, layout.offsets, next.table_.offsets);
    }
    if (!outcome.success()) {
      return outcome;
    }
    if (position != layout.total) {
      return {Status::incomplete, Stage::upload};
    }
    status = table ? Validate{next.batch_, next.table_}.check() : next.batch_.check();
    if (status != Status::ok) {
      return {status, Stage::upload};
    }
    result = std::move(next);
    return {};
  }

  Batch batch() const {
    return storage_ ? batch_ : Batch{};
  }

  Table table() const {
    return storage_ ? table_ : Table{};
  }

  bool matches(const Engine& engine) const {
    return storage_ && engine.context().device == device_;
  }

  size_t bytes() const {
    return storage_ ? storage_->buffer().bytes : 0;
  }

private:
  std::unique_ptr<blas::wmma::detail::Allocation> storage_;
  vx_device_h device_ = nullptr;
  Batch batch_;
  Table table_;
};

} // namespace aigpu::flash::paged

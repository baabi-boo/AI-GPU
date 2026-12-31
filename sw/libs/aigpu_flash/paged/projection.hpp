// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "packed.hpp"
#include "transaction.hpp"
#include "../training.hpp"

namespace aigpu::flash::paged {

/// Own a host copy of both ragged metadata arrays. This is independent
/// of the KV cache lifetime, so callers can plan and upload the packed
/// projection descriptors before staging cache updates.
class PrefixPlan {
public:
  PrefixPlan() = default;
  PrefixPlan(PrefixPlan&&) noexcept = default;
  PrefixPlan& operator=(PrefixPlan&&) noexcept = default;

  static Status capture(Batch host, Times times, PrefixPlan& output) {
    Status status = host.check();
    if (status != Status::ok) {
      return status;
    }
    return describe(host.grid, times, [&](size_t index, Sequence& value) {
      return host.get(index, value);
    }, output);
  }

  /// A self-attention prefill or decode step projects exactly one query
  /// for each new key, independently of any retained context.
  static Status self_attention(const Snapshot& base, Span<const Change> changes, PrefixPlan& output) {
    Demand demand;
    Status status = base.demand(changes, demand);
    if (status != Status::ok) {
      return status;
    }
    const auto& grid = base.config().grid;
    return describe(grid, Times::queries, [&](size_t index, Sequence& value) {
      const auto& change = changes[index];
      Status result = change.sequence(grid, value);
      if (result != Status::ok) {
        return result;
      }
      if (value.queries != change.append
          || (change.append && value.query_origin != value.key_position(change.keep))) {
        return Status::invalid_argument;
      }
      return Status::ok;
    }, output);
  }

  /// For cross attention or speculative cache updates, only the incoming
  /// KV rows need to be split from the packed projection.
  static Status appended(const Snapshot& base, Span<const Change> changes, PrefixPlan& output) {
    Demand demand;
    Status status = base.demand(changes, demand);
    if (status != Status::ok) {
      return status;
    }
    return describe(base.config().grid, Times::keys, [&](size_t index, Sequence& value) {
      const Change& change = changes[index];
      value = {0, change.append, 0, change.append ? change.key_origin + change.keep : 0};
      return Status::ok;
    }, output);
  }

  Prefix prefix() const & {
    if (offsets_.empty()) {
      return {};
    }
    return {{grid_, detail::host_buffer(sequences_)}, detail::host_buffer(offsets_), offsets_.back(),
            times_};
  }

  Prefix prefix() const && = delete;

  size_t bytes() const {
    return sequences_.size() * sizeof(Sequence) + offsets_.size() * sizeof(uint32_t);
  }

  Status shape(Feature feature, Form form, quant::Specification encoding,
               quant::Shape& output) const {
    if (offsets_.empty()) {
      return Status::invalid_argument;
    }
    Vectors vectors;
    Status status = Vectors::select(grid_, feature, vectors);
    if (status != Status::ok) {
      return status;
    }
    size_t rows;
    size_t cols;
    status = vectors.extent(prefix(), form, rows, cols);
    if (status != Status::ok) {
      return status;
    }
    quant::Shape next{rows, cols, Layout::row_major, encoding};
    quant::Capacity capacity;
    status = quant::storage_for(next, capacity);
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }

private:
  Geometry grid_;
  Times times_ = Times::queries;
  std::vector<Sequence> sequences_;
  std::vector<uint32_t> offsets_;

  template <typename Select>
  static Status describe(const Geometry& grid, Times times, Select select, PrefixPlan& output) {
    if (times != Times::queries && times != Times::keys) {
      return Status::unsupported;
    }
    size_t records;
    size_t offsets;
    size_t total;
    size_t slots = grid.batches;
    if (slots == SIZE_MAX || !kernels::checked_mul(slots, sizeof(Sequence), records)
        || !kernels::checked_mul(slots + 1, sizeof(uint32_t), offsets)
        || !kernels::checked_add(records, offsets, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return detail::allocate_checked([&] {
      PrefixPlan next;
      next.grid_ = grid;
      next.times_ = times;
      next.sequences_.resize(slots);
      next.offsets_.resize(slots + 1);
      for (size_t i = 0; i < slots; ++i) {
        auto& sequence = next.sequences_[i];
        Status status = select(i, sequence);
        if (status != Status::ok) {
          return status;
        }
        uint32_t count = times == Times::queries ? sequence.queries : sequence.keys;
        if (count > UINT32_MAX - next.offsets_[i]) {
          return Status::overflow;
        }
        next.offsets_[i + 1] = next.offsets_[i] + count;
      }
      Status status = next.prefix().validate();
      if (status == Status::ok) {
        output = std::move(next);
      }
      return status;
    });
  }
};

/// Split a packed projection in Q|K|V or K|V order. Query and key widths
/// may differ from the value width. The query output has the full grid
/// shape, while cache inputs exclude every padded token.
struct Projection {
  Prefix prefix;
  Tensor matrix;
  Tensor queries;
  Pair incoming;

  struct Steps {
    Repack q;
    Repack k;
    Repack v;
    size_t cells = 0;
  };

  Status plan(Steps& output) const {
    Status status = prefix.check();
    if (status != Status::ok) {
      return status;
    }
    bool self = prefix.times == Times::queries;
    if (self == queries.absent()) {
      return Status::invalid_argument;
    }
    const auto& grid = prefix.batch.grid;
    size_t first_key;
    size_t first_value;
    size_t all;
    if (!kernels::checked_mul(self ? grid.heads : 0, grid.width, first_key)
        || !kernels::checked_mul(grid.kv_heads, grid.width, first_value)
        || !kernels::checked_add(first_key, first_value, first_value)
        || !kernels::checked_mul(grid.kv_heads, grid.values, all)
        || !kernels::checked_add(first_value, all, all)
        || all > UINT32_MAX) {
      return Status::overflow;
    }
    if (matrix.cols != all) {
      return Status::invalid_shape;
    }
    Steps next;
    if (self) {
      next.q = {prefix, matrix, queries};
      status = next.q.check();
      if (status != Status::ok) {
        return status;
      }
      next.cells = queries.elements();
    }
    next.k = {prefix, matrix, incoming.keys, static_cast<uint32_t>(first_key),
              Feature::key, Form::matrix, Form::compact};
    next.v = {prefix, matrix, incoming.values, static_cast<uint32_t>(first_value),
              Feature::value, Form::matrix, Form::compact};
    status = next.k.check();
    if (status != Status::ok) {
      return status;
    }
    status = next.v.check();
    if (status != Status::ok) {
      return status;
    }
    if (incoming.keys.overlaps(incoming.values) || intersects(incoming, queries)) {
      return Status::overlap;
    }
    if (!kernels::checked_add(next.cells, incoming.keys.elements(), next.cells)
        || !kernels::checked_add(next.cells, incoming.values.elements(), next.cells)) {
      return Status::overflow;
    }
    output = next;
    return Status::ok;
  }

  template <typename Runner>
  Report run(Runner& runner) const {
    Report report;
    Steps steps;
    report.status = plan(steps);
    if (report.status != Status::ok) {
      return report;
    }
    if (!queries.absent() && !report.submit(runner, Step::query, steps.q)) {
      return report;
    }
    if (!report.submit(runner, Step::key_value, steps.k)
        || !report.submit(runner, Step::key_value, steps.v)) {
      return report;
    }
    report.finish(steps.cells);
    return report;
  }
};

} // namespace aigpu::flash::paged

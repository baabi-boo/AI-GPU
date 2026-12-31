// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reverse_index.hpp"
#include "../paged/catalog.hpp"

namespace aigpu::flash::latent {

/// A two-pass CSR transpose. Temporary per-page cursors are reused
/// from the offsets table and restored before publication.
class ReversePlan {
public:
  ReversePlan() = default;
  ReversePlan(ReversePlan&&) noexcept = default;
  ReversePlan& operator=(ReversePlan&&) noexcept = default;

  struct Size {
    size_t offsets = 0;
    size_t links = 0;
    size_t total = 0;
  };

  static Status describe(Batch batch, const paged::Table& table, Size& output) {
    Metrics metrics;
    Status status = tensor::run_host(paged::Validate{batch, table}, 1, metrics);
    if (status != Status::ok) {
      return status;
    }
    if (table.pool.heads != 1) {
      return Status::invalid_shape;
    }
    size_t count = 0;
    status = each(batch, table, [&](uint32_t, Reference) {
      ++count;
    });
    if (status != Status::ok) {
      return status;
    }
    Size next;
    size_t rows = table.pool.pages;
    if (rows == SIZE_MAX || count > UINT32_MAX
        || !kernels::checked_mul(rows + 1, sizeof(uint32_t), next.offsets)
        || !kernels::checked_mul(count, sizeof(Reference), next.links)
        || !kernels::checked_add(next.offsets, next.links, next.total)
        || next.total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    output = next;
    return Status::ok;
  }

  static Status build(Batch batch, const paged::Table& table, size_t budget, ReversePlan& output) {
    Size shape;
    Status status = describe(batch, table, shape);
    if (status != Status::ok) {
      return status;
    }
    if (shape.total > budget) {
      return Status::insufficient_storage;
    }
    return paged::detail::allocate_checked([&] {
      ReversePlan result;
      result.epoch_ = table.epoch;
      result.size_ = shape;
      result.offsets_.resize(shape.offsets / sizeof(uint32_t));
      result.links_.resize(shape.links / sizeof(Reference));
      Status step = result.populate(batch, table);
      if (step != Status::ok) {
        return step;
      }
      output = std::move(result);
      return Status::ok;
    });
  }

  ReverseIndex index() const & {
    if (offsets_.empty()) {
      return {};
    }
    return {paged::detail::host_buffer(offsets_), paged::detail::host_buffer(links_), epoch_,
            static_cast<uint32_t>(links_.size())};
  }

  ReverseIndex index() const && = delete;

  Size size() const {
    return offsets_.empty() ? Size{} : size_;
  }

private:
  uint64_t epoch_ = 0;
  Size size_;
  std::vector<uint32_t> offsets_;
  std::vector<Reference> links_;

  template <typename Visit>
  static Status each(Batch batch, const paged::Table& table, Visit visit) {
    for (size_t slot = 0; slot < batch.grid.batches; ++slot) {
      Sequence sequence;
      Status status = batch.get(slot, sequence);
      if (status != Status::ok) {
        return status;
      }
      paged::Mapping mapping;
      status = table.select(slot, sequence.keys, mapping);
      if (status != Status::ok) {
        return status;
      }
      size_t blocks = table.pool.blocks(sequence.keys, mapping.offset);
      for (size_t block = 0; block < blocks; ++block) {
        visit(mapping.blocks[block].page,
              Reference{static_cast<uint32_t>(slot), static_cast<uint32_t>(block)});
      }
    }
    return Status::ok;
  }

  Status populate(Batch batch, const paged::Table& table) {
    Status status = each(batch, table, [&](uint32_t page, Reference) {
      ++offsets_[static_cast<size_t>(page) + 1];
    });
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 1; i < offsets_.size(); ++i) {
      offsets_[i] += offsets_[i - 1];
    }
    if (offsets_.back() != links_.size()) {
      return Status::incomplete;
    }
    status = each(batch, table, [&](uint32_t page, Reference link) {
      links_[offsets_[page]++] = link;
    });
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = offsets_.size() - 1; i; --i) {
      offsets_[i] = offsets_[i - 1];
    }
    offsets_[0] = 0;
    return index().validate(batch, table);
  }
};

} // namespace aigpu::flash::latent

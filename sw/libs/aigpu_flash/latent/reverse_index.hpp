// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::flash::latent {

/// A logical page reference. A single physical page can appear several
/// times, with different cropped intervals, in the same training batch.
struct Reference {
  uint32_t batch = 0;
  uint32_t block = 0;

  bool before(Reference other) const {
    return batch < other.batch || (batch == other.batch && block < other.block);
  }

  bool same(Reference other) const {
    return batch == other.batch && block == other.block;
  }
};

/// The transpose of the sequence-to-page relation. CSR row i enumerates
/// references to physical page i in increasing (batch, logical block)
/// order. This gives each physical gradient cell exactly one writer.
struct alignas(8) ReverseIndex {
  Buffer offsets;
  Buffer links;
  uint64_t epoch = 0;
  uint32_t count = 0;
  uint32_t reserved = 0;

  bool absent() const {
    return offsets.absent() && links.absent() && !epoch && !count && !reserved;
  }

  bool overlaps(Region region) const {
    return offsets.region().overlaps(region) || links.region().overlaps(region);
  }

  Status check(Batch batch, const paged::Table& table) const {
    Status status = paged::Validate{batch, table}.check();
    if (status != Status::ok) {
      return status;
    }
    if (reserved || epoch != table.epoch) {
      return Status::wrong_order;
    }
    size_t rows = table.pool.pages;
    if (rows == SIZE_MAX || count > batch.grid.kv_rows()) {
      return Status::overflow;
    }
    status = records<uint32_t>(offsets, rows + 1);
    if (status != Status::ok) {
      return status;
    }
    if (count) {
      status = records<Reference>(links, count);
      if (status != Status::ok) {
        return status;
      }
    } else if (!links.absent()) {
      return Status::invalid_argument;
    }
    if (offsets.region().overlaps(links.region()) || batch.overlaps(offsets.region())
        || batch.overlaps(links.region()) || table.overlaps(offsets.region())
        || table.overlaps(links.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  /// Validate both directions of the relation. Checking only links
  /// supplied in the CSR would miss dropped gradient contributions.
  Status validate(Batch batch, const paged::Table& table, size_t workers = 1,
                  size_t worker = 0) const {
    Status status = check(batch, table);
    if (status != Status::ok) {
      return status;
    }
    Metrics ignored;
    status = paged::Validate{batch, table}.run(workers, worker, ignored);
    if (status != Status::ok) {
      return status;
    }
    Interval sequences;
    status = kernels::partition(batch.grid.batches, workers, worker, sequences);
    if (status != Status::ok) {
      return status;
    }
    for (size_t b = sequences.begin; b < sequences.end; ++b) {
      status = verify_sequence(batch, table, b);
      if (status != Status::ok) {
        return status;
      }
    }
    Interval pages;
    status = kernels::partition(table.pool.pages, workers, worker, pages);
    if (status != Status::ok) {
      return status;
    }
    for (size_t page = pages.begin; page < pages.end; ++page) {
      status = verify_page(batch, table, page);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  /// Visit logical rows for one physical token, ignoring portions of
  /// a cropped first or last page that the sequence does not contain.
  template <typename Visitor>
  Status visit(Batch batch, const paged::Table& table, size_t physical, Visitor visitor) const {
    Status status = check(batch, table);
    if (status != Status::ok) {
      return status;
    }
    return visit_checked(batch, table, physical, visitor);
  }

private:
  friend struct CacheGradient;

  /// CacheGradient validates its complete reverse index once per worker.
  template <typename Visitor>
  Status visit_checked(Batch batch, const paged::Table& table, size_t physical, Visitor& visitor) const {
    if (physical >= table.pool.slots() || table.pool.heads != 1) {
      return Status::invalid_argument;
    }
    size_t page = physical / table.pool.tokens;
    size_t inner = physical % table.pool.tokens;
    Interval range;
    Status status = interval(table, page, range);
    if (status != Status::ok) {
      return status;
    }
    auto references = links.as<const Reference>();
    for (size_t i = range.begin; i < range.end; ++i) {
      const auto& link = references[i];
      paged::Mapping mapping;
      status = resolve(batch, table, page, link, mapping);
      if (status != Status::ok) {
        return status;
      }
      uint64_t position = static_cast<uint64_t>(link.block) * table.pool.tokens + inner;
      if (position < mapping.offset || position - mapping.offset >= mapping.length) {
        continue;
      }
      size_t row = static_cast<size_t>(link.batch) * batch.grid.keys
                 + static_cast<size_t>(position - mapping.offset);
      status = visitor(row);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status interval(const paged::Table& table, size_t page, Interval& output) const {
    if (page >= table.pool.pages) {
      return Status::invalid_argument;
    }
    auto starts = offsets.as<const uint32_t>();
    size_t first = starts[page];
    size_t end = starts[page + 1];
    if (first > end || end > count || (!page && first)
        || (page + 1 == table.pool.pages && end != count)) {
      return Status::malformed;
    }
    output = {first, end};
    return Status::ok;
  }

  Status verify_sequence(Batch batch, const paged::Table& table, size_t slot) const {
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
    auto references = links.as<const Reference>();
    size_t blocks = table.pool.blocks(sequence.keys, mapping.offset);
    for (size_t block = 0; block < blocks; ++block) {
      Interval range;
      status = interval(table, mapping.blocks[block].page, range);
      if (status != Status::ok) {
        return status;
      }
      Reference target{static_cast<uint32_t>(slot), static_cast<uint32_t>(block)};
      size_t first = range.begin;
      size_t last = range.end;
      while (first < last) {
        size_t probe = first + (last - first) / 2;
        if (references[probe].before(target)) {
          first = probe + 1;
        } else {
          last = probe;
        }
      }
      if (first == range.end || !references[first].same(target)) {
        return Status::incomplete;
      }
    }
    return Status::ok;
  }

  Status verify_page(Batch batch, const paged::Table& table, size_t page) const {
    Interval range;
    Status status = interval(table, page, range);
    if (status != Status::ok) {
      return status;
    }
    auto references = links.as<const Reference>();
    for (size_t i = range.begin; i < range.end; ++i) {
      Reference link = references[i];
      if (i > range.begin && !references[i - 1].before(link)) {
        return Status::malformed;
      }
      paged::Mapping mapping;
      status = resolve(batch, table, page, link, mapping);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  static Status resolve(Batch batch, const paged::Table& table, size_t page, Reference link,
                        paged::Mapping& mapping) {
    Sequence sequence;
    Status status = batch.get(link.batch, sequence);
    if (status != Status::ok) {
      return status;
    }
    status = table.select(link.batch, sequence.keys, mapping);
    if (status != Status::ok) {
      return status;
    }
    if (link.block >= table.pool.blocks(sequence.keys, mapping.offset)) {
      return Status::malformed;
    }
    const auto& entry = mapping.blocks[link.block];
    if (entry.page != page) {
      return Status::malformed;
    }
    return entry.check(table.pool, table.epoch, mapping.leases);
  }
};

static_assert(sizeof(Reference) == 8 && sizeof(ReverseIndex) == 48);

} // namespace aigpu::flash::latent

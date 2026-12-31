// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

namespace aigpu::moe {

/// Structural verification for a received compact table. This checks
/// conservation, permutation, alignment and epochs without requiring
/// the original logits or the dense gate tape.
struct alignas(8) Audit {
  Map map;

  size_t elements() const {
    return size_t(map.spec.tokens) + map.spec.rows() + map.spec.experts;
  }

  bool overlaps(Region region) const {
    return map.overlaps(region);
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    size_t items;
    return kernels::checked_add(map.spec.tokens, map.spec.rows(), items)
           && kernels::checked_add(items, map.spec.experts, items)
             ? Status::ok : Status::overflow;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Reader reader;
    Status status = Reader::open(map, reader);
    if (status != Status::ok) {
      return status;
    }
    status = records(map.spec.tokens, workers, worker, metrics, [&](size_t token) {
      return verify(reader, token);
    });
    if (status != Status::ok) {
      return status;
    }
    status = records(map.spec.rows(), workers, worker, metrics, [&](size_t position) {
      Row row;
      float weight;
      return reader.owner(position, row, weight);
    });
    if (status != Status::ok) {
      return status;
    }
    status = records(map.spec.experts, workers, worker, metrics, [&](size_t expert) {
      return extent(reader, expert);
    });
    if (status != Status::ok || worker) {
      return status;
    }
    return totals();
  }

private:
  Status verify(const Reader& reader, size_t token) const {
    auto assignments = map.assignments.as<const Assignment>();
    bool active = false;
    for (size_t rank = 0; rank < map.spec.top; ++rank) {
      Assignment item;
      Status status = reader.lookup(token, rank, item);
      if (status != Status::ok) {
        return status;
      }
      if (!rank) {
        active = item.expert != none;
      } else if ((item.expert != none) != active) {
        return Status::malformed;
      }
      if (active) {
        for (size_t previous = 0; previous < rank; ++previous) {
          if (assignments[map.spec.slot(token, previous)].expert == item.expert) {
            return Status::malformed;
          }
        }
      }
    }
    return Status::ok;
  }

  Status extent(const Reader& reader, size_t expert) const {
    Range slice;
    Status status = reader.range(expert, slice);
    if (status != Status::ok) {
      return status;
    }
    size_t next = expert + 1;
    size_t boundary = next == map.spec.experts
                        ? map.summary.as<const Summary>()[0].padded
                        : map.ranges.as<const Range>()[next].first;
    if ((!expert && slice.first) || slice.end() != boundary) {
      return Status::malformed;
    }
    return Status::ok;
  }

  Status totals() const {
    auto slots = map.assignments.as<const Assignment>();
    const Summary& summary = map.summary.as<const Summary>()[0];
    uint32_t requested = 0;
    uint32_t accepted = 0;
    for (size_t i = 0; i < map.spec.assignments(); ++i) {
      requested += slots[i].expert != none;
      accepted += slots[i].accepted();
    }
    if (requested != summary.requested || accepted != summary.accepted) {
      return Status::incomplete;
    }
    auto ranges = map.ranges.as<const Range>();
    uint32_t used = 0;
    uint64_t assigned = 0;
    uint64_t peak = 0;
    uint64_t dropped = 0;
    for (size_t i = 0; i < map.spec.experts; ++i) {
      used += ranges[i].count != 0;
      assigned += ranges[i].count;
      uint64_t demand = ranges[i].count;
      // Only full experts can reject a request. Rescan their dropped
      // slots on a capacity-limited map without allocating dense counts.
      if (summary.dropped() && demand == map.spec.per_expert()) {
        for (size_t j = 0; j < map.spec.assignments(); ++j) {
          if (slots[j].expert == i && !slots[j].accepted()) {
            ++demand;
            ++dropped;
          }
        }
      }
      peak = kernels::maximum(peak, demand);
    }
    if (used != summary.used || assigned != accepted || dropped != summary.dropped()) {
      return Status::incomplete;
    }
    return peak == summary.peak ? Status::ok : Status::malformed;
  }
};

using AuditLaunch = tensor::Launch<Audit>;

} // namespace aigpu::moe

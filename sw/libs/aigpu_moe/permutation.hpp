// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

namespace aigpu::moe {

/// A token owns its full assignment vector. Resolve drops before
/// normalizing so that an all-dropped token has a well-defined zero.
struct alignas(8) Assign {
  Workspace workspace;

  size_t elements() const {
    return workspace.spec().tokens;
  }

  bool overlaps(Region region) const {
    return workspace.overlaps(region);
  }

  Status check() const {
    return workspace.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    const auto& summary = workspace.tape.map.summary.as<const Summary>()[0];
    Status status = summary.check(workspace.spec());
    if (status != Status::ok) {
      return status;
    }
    return records(elements(), workers, worker, metrics, [&](size_t token) {
      return assign(token, summary);
    });
  }

private:
  Status locate(const Token& state, const Summary& summary, Assignment& item,
                dnn::Total& retained) const {
    const auto& spec = workspace.spec();
    size_t i = state.token * spec.heap_slots() + item.rank;
    item.expert = workspace.candidates.as<const Candidate>()[i].index;
    if (item.expert >= spec.experts) {
      return Status::malformed;
    }
    const auto& bid = workspace.tape.bids.as<const Bid>()[spec.entry(state.token, item.expert)];
    Status status = bid.check(spec, state);
    if (status != Status::ok) {
      return status;
    }
    const auto& load = workspace.tape.loads.as<const Load>()[item.expert];
    status = load.check(spec, item.expert);
    if (status != Status::ok) {
      return status;
    }
    if (bid.choice != item.rank || bid.ordinal >= load.requested) {
      return Status::wrong_order;
    }
    size_t position = size_t(item.expert) * spec.tokens + bid.ordinal;
    if (workspace.orders.as<const uint32_t>()[position] != state.token) {
      return Status::malformed;
    }
    const auto& slice = workspace.tape.map.ranges.as<const Range>()[item.expert];
    status = slice.check(spec, item.expert);
    if (status != Status::ok) {
      return status;
    }
    if (slice.count != kernels::minimum<size_t>(load.requested, spec.per_expert())
        || slice.end() > summary.padded) {
      return Status::malformed;
    }
    if (bid.ordinal < slice.count) {
      item.row = slice.first + bid.ordinal;
      retained.add(bid.score);
    }
    return Status::ok;
  }

  Status assign(size_t token, const Summary& summary) const {
    const auto& spec = workspace.spec();
    auto& state = workspace.tape.states.as<Token>()[token];
    Status status = state.check(spec, token);
    if (status != Status::ok) {
      return status;
    }
    auto slots = workspace.tape.map.assignments.as<Assignment>();
    dnn::Total retained;
    for (uint32_t rank = 0; rank < spec.top; ++rank) {
      Assignment item{spec.epoch, static_cast<uint32_t>(token), rank};
      if (state.active) {
        status = locate(state, summary, item, retained);
        if (status != Status::ok) {
          return status;
        }
      }
      slots[spec.slot(token, rank)] = item;
    }
    state.retained = retained.value();
    double denominator = 1;
    if (spec.normalize == Normalize::selected) {
      denominator = state.selected;
    } else if (spec.normalize == Normalize::accepted) {
      denominator = state.retained;
    }
    for (size_t rank = 0; rank < spec.top; ++rank) {
      Assignment& item = slots[spec.slot(token, rank)];
      if (!item.accepted()) {
        continue;
      }
      if (!(denominator > 0)) {
        return Status::rejected;
      }
      double score = workspace.tape.bids.as<const Bid>()[spec.entry(token, item.expert)].score;
      status = dnn::narrow((score / denominator) * spec.scale, item.weight);
      if (status != Status::ok) {
        return status;
      }
      status = item.check(spec, spec.slot(token, rank));
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Gather the reverse permutation by packed row. Separate ownership
/// avoids writes through untrusted slot IDs and fills all padding.
struct alignas(8) Reverse {
  Workspace workspace;

  size_t elements() const {
    return workspace.spec().rows();
  }

  bool overlaps(Region region) const {
    return workspace.overlaps(region);
  }

  Status check() const {
    return workspace.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    const auto& summary = workspace.tape.map.summary.as<const Summary>()[0];
    Status status = summary.check(workspace.spec());
    if (status != Status::ok) {
      return status;
    }
    return records(elements(), workers, worker, metrics, [&](size_t index) {
      Row row{workspace.spec().epoch, static_cast<uint32_t>(index)};
      if (index < summary.padded) {
        Status step = locate(index, row);
        if (step != Status::ok) {
          return step;
        }
      }
      workspace.tape.map.rows.as<Row>()[index] = row;
      return Status::ok;
    });
  }

private:
  Status find(size_t index, Range& output) const {
    const auto& spec = workspace.spec();
    auto ranges = workspace.tape.map.ranges.as<const Range>();
    size_t first = 0;
    size_t last = spec.experts;
    while (first < last) {
      size_t probe = first + (last - first) / 2;
      const auto& slice = ranges[probe];
      Status status = slice.check(spec, probe);
      if (status != Status::ok) {
        return status;
      }
      if (slice.end() <= index) {
        first = probe + 1;
      } else {
        last = probe;
      }
    }
    if (first == spec.experts || ranges[first].first > index) {
      return Status::malformed;
    }
    output = ranges[first];
    return output.check(spec, first);
  }

  Status locate(size_t index, Row& row) const {
    const auto& spec = workspace.spec();
    Range slice;
    Status status = find(index, slice);
    if (status != Status::ok) {
      return status;
    }
    row.expert = slice.expert;
    if (!slice.contains(index)) {
      return Status::ok;
    }
    size_t ordinal = index - slice.first;
    size_t position = size_t(row.expert) * spec.tokens + ordinal;
    row.token = workspace.orders.as<const uint32_t>()[position];
    if (row.token >= spec.tokens) {
      return Status::malformed;
    }
    const auto& bid = workspace.tape.bids.as<const Bid>()[spec.entry(row.token, row.expert)];
    if (bid.choice >= spec.top || bid.ordinal != ordinal) {
      return Status::malformed;
    }
    row.rank = bid.choice;
    size_t slot = spec.slot(row.token, row.rank);
    const auto& forward = workspace.tape.map.assignments.as<const Assignment>()[slot];
    status = forward.check(spec, slot);
    if (status != Status::ok) {
      return status;
    }
    return forward.expert == row.expert && forward.row == index
             ? Status::ok : Status::wrong_order;
  }
};

using AssignLaunch = tensor::Launch<Assign>;
using ReverseLaunch = tensor::Launch<Reverse>;

} // namespace aigpu::moe

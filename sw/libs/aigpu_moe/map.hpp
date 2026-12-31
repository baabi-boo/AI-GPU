// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "policy.hpp"

namespace aigpu::moe {

/// The assignment array has one element per requested (token, rank)
/// position, including dropped routes. Disabled tokens have no expert.
struct alignas(8) Assignment {
  uint64_t epoch = 0;
  uint32_t token = none;
  uint32_t rank = none;
  uint32_t expert = none;
  uint32_t row = none;
  float weight = 0;
  uint32_t reserved = 0;

  bool accepted() const {
    return row != none;
  }

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || token != index / spec.top || rank != index % spec.top) {
      return Status::wrong_order;
    }
    if (reserved || !kernels::finite(weight) || weight < 0 || weight > spec.scale) {
      return Status::malformed;
    }
    if (!accepted()) {
      return !weight && (expert == none || expert < spec.experts)
               ? Status::ok : Status::malformed;
    }
    return expert < spec.experts && row < spec.rows() ? Status::ok : Status::malformed;
  }
};

/// A packed row retains its owner even in the padding of an expert.
struct alignas(8) Row {
  uint64_t epoch = 0;
  uint32_t row = none;
  uint32_t expert = none;
  uint32_t token = none;
  uint32_t rank = none;

  bool padding() const {
    return token == none;
  }

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || row != index) {
      return Status::wrong_order;
    }
    if (padding()) {
      return rank == none && (expert == none || expert < spec.experts)
               ? Status::ok : Status::malformed;
    }
    return expert < spec.experts && token < spec.tokens && rank < spec.top
             ? Status::ok : Status::malformed;
  }
};

struct alignas(8) Range {
  uint64_t epoch = 0;
  uint32_t expert = none;
  uint32_t first = 0;
  uint32_t count = 0;
  uint32_t stride = 0;

  size_t end() const {
    return size_t(first) + stride;
  }

  bool contains(size_t row) const {
    return first <= row && row - first < count;
  }

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || expert != index) {
      return Status::wrong_order;
    }
    if (first > spec.rows() || stride > spec.rows() - first || first % spec.alignment
        || stride % spec.alignment || count > stride || stride - count >= spec.alignment
        || count > spec.per_expert()) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Summary {
  uint64_t epoch = 0;
  uint32_t active = 0;
  uint32_t accepted = 0;
  uint32_t requested = 0;
  uint32_t padded = 0;
  uint32_t used = 0;
  uint32_t peak = 0;
  double balance = 0;
  double z_loss = 0;
  double entropy = 0;

  uint32_t dropped() const {
    return requested - accepted;
  }

  double drop_fraction() const {
    return requested ? double(dropped()) / requested : 0;
  }

  double imbalance(size_t experts) const {
    return requested ? (double(peak) * experts) / requested : 0;
  }

  Status check(const Spec& spec) const {
    if (epoch != spec.epoch) {
      return Status::wrong_order;
    }
    if (active > spec.tokens || requested != active * spec.top || accepted > requested
        || padded < accepted || padded > spec.rows() || padded % spec.alignment
        || used > spec.experts || used > accepted || peak > active
        || (requested && (!peak || !used))
        || (!requested && (padded || peak || used || balance || z_loss || entropy))) {
      return Status::malformed;
    }
    if (!__builtin_isfinite(balance) || !__builtin_isfinite(z_loss)
        || !__builtin_isfinite(entropy) || balance < 0 || z_loss < 0 || entropy < 0) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

template <size_t Count>
inline Status distinct(const Buffer (&fields)[Count]) {
  for (size_t i = 0; i < Count; ++i) {
    for (size_t j = 0; j < i; ++j) {
      if (fields[i].region().overlaps(fields[j].region())) {
        return Status::overlap;
      }
    }
  }
  return Status::ok;
}

/// A compact routing table can outlive the dense scores and gate
/// workspace. Its extent is known before dispatch even with no limits.
struct alignas(8) Map {
  Spec spec;
  Buffer summary;
  Buffer ranges;
  Buffer assignments;
  Buffer rows;

  bool overlaps(Region region) const {
    return summary.region().overlaps(region) || ranges.region().overlaps(region)
        || assignments.region().overlaps(region) || rows.region().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check() const {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Summary>(summary, 1);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Range>(ranges, spec.experts);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Assignment>(assignments, spec.assignments());
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Row>(rows, spec.rows());
    if (status != Status::ok) {
      return status;
    }
    Buffer fields[] = {summary, ranges, assignments, rows};
    return distinct(fields);
  }
};

/// Accessors validate both ends of a live link before handing out an
/// index. Numeric kernels never use an unchecked ID to address tensors.
class Reader {
public:
  static Status open(const Map& map, Reader& result) {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    status = map.summary.as<const Summary>()[0].check(map.spec);
    if (status != Status::ok) {
      return status;
    }
    result.map_ = &map;
    return Status::ok;
  }

  static Status open(const Map&&, Reader&) = delete;

  Status range(size_t expert, Range& output) const {
    if (!map_ || expert >= map_->spec.experts) {
      return Status::invalid_argument;
    }
    const auto& item = map_->ranges.as<const Range>()[expert];
    Status status = item.check(map_->spec, expert);
    if (status != Status::ok) {
      return status;
    }
    if (item.end() > map_->summary.as<const Summary>()[0].padded) {
      return Status::malformed;
    }
    output = item;
    return Status::ok;
  }

  Status lookup(size_t token, size_t rank, Assignment& output) const {
    if (!map_ || token >= map_->spec.tokens || rank >= map_->spec.top) {
      return Status::invalid_argument;
    }
    size_t index = map_->spec.slot(token, rank);
    const auto& item = map_->assignments.as<const Assignment>()[index];
    Status status = item.check(map_->spec, index);
    if (status != Status::ok) {
      return status;
    }
    if (item.accepted()) {
      const auto& reverse = map_->rows.as<const Row>()[item.row];
      status = verify(item, reverse, item.row);
      if (status != Status::ok) {
        return status;
      }
    }
    output = item;
    return Status::ok;
  }

  Status owner(size_t position, Row& output, float& weight) const {
    if (!map_ || position >= map_->spec.rows()) {
      return Status::invalid_argument;
    }
    const auto& item = map_->rows.as<const Row>()[position];
    Status status = item.check(map_->spec, position);
    if (status != Status::ok) {
      return status;
    }
    if (item.padding()) {
      size_t padded = map_->summary.as<const Summary>()[0].padded;
      if (position >= padded) {
        if (item.expert != none) {
          return Status::malformed;
        }
      } else {
        Range slice;
        status = range(item.expert, slice);
        if (status != Status::ok) {
          return status;
        }
        if (position < size_t(slice.first) + slice.count || position >= slice.end()) {
          return Status::malformed;
        }
      }
      weight = 0;
    } else {
      size_t index = map_->spec.slot(item.token, item.rank);
      const auto& forward = map_->assignments.as<const Assignment>()[index];
      status = forward.check(map_->spec, index);
      if (status != Status::ok) {
        return status;
      }
      status = verify(forward, item, position);
      if (status != Status::ok) {
        return status;
      }
      weight = forward.weight;
    }
    output = item;
    return Status::ok;
  }

private:
  const Map* map_ = nullptr;

  Status verify(const Assignment& assignment, const Row& row, size_t index) const {
    Status status = row.check(map_->spec, index);
    if (status != Status::ok) {
      return status;
    }
    if (assignment.expert != row.expert || assignment.token != row.token
        || assignment.rank != row.rank || assignment.row != index) {
      return Status::malformed;
    }
    Range slice;
    status = range(row.expert, slice);
    if (status != Status::ok) {
      return status;
    }
    return slice.contains(index) ? Status::ok : Status::malformed;
  }
};

static_assert(sizeof(Summary) == 56 && sizeof(Range) == 24);
static_assert(sizeof(Assignment) == 32 && sizeof(Row) == 24 && sizeof(Map) == 112);

} // namespace aigpu::moe

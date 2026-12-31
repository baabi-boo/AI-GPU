// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

namespace aigpu::moe {

/// Ragged sequences cover consecutive token rows. A zero weight
/// excludes a sequence from the objective without disabling its routes.
struct alignas(8) Sequences {
  Buffer offsets;
  Buffer weights;
  uint32_t count = 0;
  uint32_t reserved = 0;

  bool overlaps(Region region) const {
    return offsets.region().overlaps(region) || weights.region().overlaps(region);
  }

  Status check() const {
    if (!count || reserved) {
      return Status::invalid_argument;
    }
    size_t extent;
    if (!kernels::checked_add(count, 1, extent)) {
      return Status::overflow;
    }
    Status status = dnn::records<uint32_t>(offsets, extent);
    if (status != Status::ok) {
      return status;
    }
    return dnn::records<float>(weights, count, true);
  }
};

struct alignas(8) SequenceSummary {
  uint64_t epoch = 0;
  uint32_t sequence = none;
  uint32_t first = 0;
  uint32_t end = 0;
  uint32_t active = 0;
  double weight = 0;
  double balance = 0;
  double z_loss = 0;
  double entropy = 0;

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || sequence != index) {
      return Status::wrong_order;
    }
    if (first > end || end > spec.tokens || active > end - first
        || !__builtin_isfinite(weight) || weight < 0
        || !__builtin_isfinite(balance) || balance < 0
        || !__builtin_isfinite(z_loss) || z_loss < 0
        || !__builtin_isfinite(entropy) || entropy < 0) {
      return Status::malformed;
    }
    if (!active && (weight || balance || z_loss || entropy)) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Objective {
  uint64_t epoch = 0;
  uint32_t sequences = 0;
  uint32_t contributing = 0;
  double weight = 0;
  double balance = 0;
  double z_loss = 0;
  double entropy = 0;

  Status check(const Spec& spec, size_t count) const {
    if (epoch != spec.epoch || sequences != count) {
      return Status::wrong_order;
    }
    if (contributing > sequences || !__builtin_isfinite(weight) || weight < 0
        || !__builtin_isfinite(balance) || balance < 0
        || !__builtin_isfinite(z_loss) || z_loss < 0
        || !__builtin_isfinite(entropy) || entropy < 0
        || (contributing && !weight)
        || (!contributing && (weight || balance || z_loss || entropy))) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Local {
  Buffer summaries;
  Buffer loads;
  Buffer objective;
  uint32_t count = 0;
  uint32_t reserved = 0;

  bool absent() const {
    return summaries.absent() && loads.absent() && objective.absent() && !count && !reserved;
  }

  bool overlaps(Region region) const {
    return summaries.region().overlaps(region) || loads.region().overlaps(region)
        || objective.region().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check(const Tape& tape) const {
    Status status = tape.check();
    if (status != Status::ok) {
      return status;
    }
    if (!count || reserved) {
      return Status::invalid_argument;
    }
    size_t entries;
    if (!kernels::checked_mul(tape.spec().experts, count, entries)) {
      return Status::overflow;
    }
    status = dnn::records<SequenceSummary>(summaries, count);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Load>(loads, entries);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Objective>(objective, 1);
    if (status != Status::ok) {
      return status;
    }
    Buffer fields[] = {summaries, loads, objective};
    for (Buffer field : fields) {
      if (tape.overlaps(field.region())) {
        return Status::overlap;
      }
    }
    return distinct(fields);
  }

  static Status capacity(const Spec& spec, uint32_t count, size_t& bytes) {
    Status status = spec.check();
    if (status != Status::ok) {
      return status;
    }
    if (!count) {
      return Status::invalid_shape;
    }
    size_t row;
    size_t regions;
    size_t result;
    if (!kernels::checked_mul(spec.experts, sizeof(Load), row)
        || !kernels::checked_add(row, sizeof(SequenceSummary), row)
        || !kernels::checked_mul(count, row, regions)
        || !kernels::checked_add(regions, sizeof(Objective), result)
        || result > PTRDIFF_MAX) {
      return Status::overflow;
    }
    bytes = result;
    return Status::ok;
  }

  static Status bind(const Tape& tape, uint32_t count, Buffer allocation, Local& output) {
    size_t bytes;
    Status status = capacity(tape.spec(), count, bytes);
    if (status != Status::ok) {
      return status;
    }
    status = allocation.check(bytes, 8);
    if (status != Status::ok) {
      return status;
    }
    Local next;
    next.count = count;
    size_t header = sizeof(Objective);
    size_t summaries = sizeof(SequenceSummary) * count;
    status = allocation.subrange(0, header, next.objective);
    if (status == Status::ok) {
      status = allocation.subrange(header, summaries, next.summaries);
    }
    if (status == Status::ok) {
      status = allocation.subrange(header + summaries, bytes - header - summaries, next.loads);
    }
    if (status == Status::ok) {
      status = next.check(tape);
    }
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }
};

static_assert(sizeof(SequenceSummary) == 56 && sizeof(Objective) == 48 && sizeof(Local) == 56);

} // namespace aigpu::moe

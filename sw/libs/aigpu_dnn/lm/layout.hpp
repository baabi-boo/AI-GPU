// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "derivative.hpp"

namespace aigpu::dnn::lm {

/// Dense 8-byte records precede all external 4-byte values. The
/// device uploads and downloads no part of the private workspace.
enum Slot : size_t {
  Shards,
  Distributions,
  Evidence,
  Batch,
  Derivatives,
  Accumulators,
  Report,
  Predictions,
  Loss,
  Logits,
  Partition,
  DInput,
  DWeight,
  DBias,
  Input,
  Weight,
  Bias,
  Labels,
  Samples,
  Classes,
  Upstream,
  Slots
};

struct Section {
  size_t offset = 0;
  size_t count = 0;
  size_t bytes = 0;
};

inline constexpr size_t alignment(size_t slot) {
  return slot <= Report ? 8 : 4;
}

/// Checked layout of one resident allocation. Build once on the
/// host. Device descriptors can independently verify their extents.
class Plan {
public:
  static Status build(Config config, Plan& result) {
    Plan plan;
    plan.shape_ = {config};
    Status status = plan.describe();
    if (status == Status::ok) {
      plan.ready_ = true;
      result = plan;
    }
    return status;
  }

  Shape shape() const {
    return shape_;
  }

  bool ready() const {
    return ready_;
  }

  Sizes sizes() const {
    return sizes_;
  }

  Section section(size_t index) const {
    return index < Slots ? sections_[index] : Section{};
  }

  Status locate(Buffer resident, size_t index, Buffer& output) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    if (index >= Slots) {
      return Status::invalid_argument;
    }
    Status status = resident.check(sizes_.device_bytes, 8);
    if (status != Status::ok) {
      return status;
    }
    const auto& item = sections_[index];
    if (!item.bytes) {
      output = {};
      return Status::ok;
    }
    return resident.subrange(item.offset, item.bytes, output);
  }

private:
  Shape shape_;
  Section sections_[Slots]{};
  Sizes sizes_{};
  bool ready_ = false;

  template <typename T>
  Status place(size_t index, size_t count, size_t& next) {
    size_t bytes;
    if (next % alignof(T) || alignment(index) < alignof(T)) {
      return Status::misaligned;
    }
    if (!kernels::checked_mul(count, sizeof(T), bytes)) {
      return Status::overflow;
    }
    sections_[index] = {next, count, bytes};
    if (!kernels::checked_add(next, bytes, next) || next > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status describe() {
    Status status = shape_.check();
    if (status != Status::ok) {
      return status;
    }
    const Shape& s = shape_;
    size_t next = 0;
    size_t rows = s.config.rows;
    size_t classes = s.config.classes;
    status = place<Partial>(Shards, s.partials(), next);
    if (status == Status::ok) {
      status = place<Row>(Distributions, rows, next);
    }
    if (status == Status::ok) {
      status = place<LossRecord>(Evidence, rows, next);
    }
    if (status == Status::ok) {
      status = place<Statistics>(Batch, 1, next);
    }
    if (status == Status::ok) {
      status = place<Delta>(Derivatives, s.derivatives(), next);
    }
    if (status == Status::ok) {
      status = place<Accumulator>(Accumulators, s.accumulators(), next);
    }
    if (status != Status::ok) {
      return status;
    }
    sizes_.workspace_bytes = next;
    sizes_.input = s.input();
    sizes_.weight = s.weights();
    sizes_.logits = s.logits();
    sizes_.prediction = s.has(AIGPU_LM_PREDICTION) ? rows : 0;
    sizes_.log_partition = s.has(AIGPU_LM_LOG_PARTITION) ? rows : 0;
    sizes_.loss = s.losses();
    sizes_.upstream = s.train() ? s.losses() : 0;
    sizes_.chunk = s.chunk();
    sizes_.blocks = s.blocks();
    status = place<Summary>(Report, 1, next);
    if (status != Status::ok) {
      return status;
    }
    const size_t counts[] = {
      static_cast<size_t>(sizes_.prediction), s.losses(), s.logits(), static_cast<size_t>(sizes_.log_partition),
      s.has(AIGPU_LM_D_INPUT) ? s.input() : 0,
      s.has(AIGPU_LM_D_WEIGHT) ? s.weights() : 0,
      s.has(AIGPU_LM_D_BIAS) ? classes : 0,
      s.input(), s.weights(), s.has(AIGPU_LM_BIAS) ? classes : 0, rows,
      s.has(AIGPU_LM_SAMPLE_WEIGHTS) ? rows : 0,
      s.has(AIGPU_LM_CLASS_WEIGHTS) ? classes : 0,
      s.train() ? s.losses() : 0
    };
    static_assert(sizeof(counts) / sizeof(*counts) == Slots - Predictions);
    for (size_t i = Predictions; i < Slots; ++i) {
      size_t count = counts[i - Predictions];
      status = i == Predictions || i == Labels ? place<uint32_t>(i, count, next)
                                               : place<float>(i, count, next);
      if (status != Status::ok) {
        return status;
      }
    }
    sizes_.staging_bytes = sections_[Input].offset - sizes_.workspace_bytes;
    sizes_.device_bytes = next;
    return Status::ok;
  }
};

} // namespace aigpu::dnn::lm

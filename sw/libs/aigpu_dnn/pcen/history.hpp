// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::pcen::detail {

/// Save the two words separately so the backward recurrence can
/// recover small displacements from a much larger reference.
struct Row {
  double* values;
  size_t channels;

  Total get(size_t c) const {
    return {values[2*c], values[2*c+1]};
  }

  void set(size_t c, Total value) const {
    values[2*c] = value.high;
    values[2*c+1] = value.low;
  }

  void merge(size_t c, Total term) const {
    auto sum = get(c);
    sum.merge(term);
    set(c, sum);
  }

  void clear() const {
    for (size_t i = 0; i < 2*channels; ++i) {
      values[i] = 0;
    }
  }

  void copy(Row source) const {
    for (size_t c = 0; c < channels; ++c) {
      set(c, source.get(c));
    }
  }
};

/// One monotone scan across channels. A candidate leaves the deque
/// permanently when a larger value arrives or the left edge advances.
/// Equal values remain in insertion order until they expire.
class Selection {
public:
  Selection(const float* source, size_t channels, uint32_t radius, double* queue)
    : source_(source), channels_(channels), radius_(radius), queue_(queue) {}

  size_t next() {
    size_t center = at_++;
    if (!radius_) {
      return center;
    }
    size_t right = channels_;
    if (channels_-1-center > radius_) {
      right = center + radius_ + 1;
    }
    while (added_ < right) {
      while (first_ < end_ && source_[size_t(queue_[end_-1])] < source_[added_]) {
        --end_;
      }
      queue_[end_++] = added_++;
    }
    size_t left = center > radius_ ? center-radius_ : 0;
    while (queue_[first_] < left) {
      ++first_;
    }
    return size_t(queue_[first_]);
  }

private:
  const float* source_;
  size_t channels_;
  size_t radius_;
  double* queue_;
  size_t at_ = 0;
  size_t added_ = 0;
  size_t first_ = 0;
  size_t end_ = 0;
};

struct Record {
  const Data& data;
  const Model& model;
  const Config& cfg;
  size_t batch;
  size_t frames;

  Record(const Data& scene, size_t index)
    : data(scene), model(data.model), cfg(model.config), batch(index), frames(cfg.frames) {}

  Record(const Data&&, size_t) = delete;

  Status open() {
    if (batch >= cfg.batches) {
      return Status::invalid_argument;
    }
    if (model.has(AIGPU_PCEN_LENGTHS)) {
      frames = data.planes[Lengths].as<const uint32_t>()[batch];
      if (frames > cfg.frames) {
        return Status::malformed;
      }
    }
    for (size_t c = 0; c < cfg.channels; ++c) {
      Parameters p;
      auto status = Parameters::read(data, c, p);
      if (status != Status::ok) {
        return status;
      }
      if (initial(c).high < 0) {
        return Status::invalid_argument;
      }
    }
    return Status::ok;
  }

  size_t frame(size_t t) const {
    return batch*cfg.frames + t;
  }

  size_t signal(size_t t, size_t c) const {
    return frame(t)*cfg.channels+c;
  }

  size_t state(size_t c) const {
    return batch*cfg.channels+c;
  }

  Total initial(size_t c) const {
    auto x = data.source(Initial);
    return {x.data ? x[state(c)] : 0, 0};
  }

  Status restart(size_t t, bool& result) const {
    if (t >= frames) {
      return Status::invalid_argument;
    }
    result = !t;
    if (model.has(AIGPU_PCEN_RESET)) {
      uint32_t flag = data.planes[Reset].as<const uint32_t>()[frame(t)];
      if (flag > 1) {
        return Status::malformed;
      }
      result |= flag != 0;
    }
    return Status::ok;
  }

  const float* references(size_t t) const {
    size_t slot = model.has(AIGPU_PCEN_REFERENCE) ? Reference : Input;
    return data.source(slot).data + signal(t, 0);
  }

  double* slab(size_t slot) const {
    auto values = data.temporary(slot);
    return values.data ? values.data + batch*(values.size/cfg.batches) : nullptr;
  }

  Row row(size_t slot, size_t index = 0) const {
    auto values = slab(slot);
    return {values ? values + index*cfg.channels*2 : nullptr, cfg.channels};
  }

  /// Clear padding without reading either the signal or control
  /// values outside the active prefix.
  Status pad(size_t slot, Metrics& metrics) const {
    if (!model.count(slot)) {
      return Status::ok;
    }
    size_t end = signal(cfg.frames, 0);
    for (size_t i = signal(frames, 0); i < end; ++i) {
      auto status = data.write(slot, i, 0, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::pcen::detail

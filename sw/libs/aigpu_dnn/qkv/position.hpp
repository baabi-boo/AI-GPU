// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "storage.hpp"

namespace aigpu::dnn::qkv {

/// One sorted list of contributing tokens per rotary position.
/// Empty positions have identical consecutive offsets. Explicit
/// position IDs may repeat or move backwards within a batch.
class PositionIndex {
public:
  static Status open(const Storage& storage, PositionIndex& result) {
    Status status = storage.check();
    if (status != Status::ok) {
      return status;
    }
    if (!storage.geometry.wants(AIGPU_QKV_D_ROTARY)) {
      return Status::wrong_order;
    }
    result.storage_ = storage;
    result.ready_ = true;
    return Status::ok;
  }

  /// The count prefix becomes the scatter cursor. Inserting tokens in
  /// reverse restores ascending position within each segment, without
  /// an auxiliary array of counters.
  Status build() const {
    if (!ready_) {
      return Status::wrong_order;
    }
    const auto& g = storage_.geometry;
    auto starts = storage_.planes[Starts].as<uint32_t>();
    auto order = storage_.planes[Permutation].as<uint32_t>();
    size_t positions = g.config.positions;
    for (size_t i = 0; i <= positions; ++i) {
      starts[i] = 0;
    }
    for (size_t t = 0; t < g.tokens(); ++t) {
      order[t] = UINT32_MAX;
      uint32_t position;
      bool active;
      Status status = resolve(t, active, position);
      if (status != Status::ok) {
        return status;
      }
      if (active) {
        ++starts[size_t(position) + 1];
      }
    }
    for (size_t i = 1; i <= positions; ++i) {
      starts[i] += starts[i - 1];
    }
    uint32_t total = starts[positions];
    for (size_t t = g.tokens(); t > 0; --t) {
      uint32_t position;
      bool active;
      Status status = resolve(t - 1, active, position);
      if (status != Status::ok) {
        return status;
      }
      if (active) {
        auto& cursor = starts[size_t(position) + 1];
        if (!cursor || cursor > total) {
          return Status::malformed;
        }
        order[--cursor] = t - 1;
      }
    }
    for (size_t i = 0; i < positions; ++i) {
      starts[i] = starts[i + 1];
    }
    starts[positions] = total;
    return validate();
  }

  template <typename Visitor>
  Status visit(size_t position, Visitor visitor) const {
    if (!ready_) {
      return Status::wrong_order;
    }
    const auto& g = storage_.geometry;
    if (position >= g.config.positions) {
      return Status::invalid_argument;
    }
    auto starts = storage_.planes[Starts].as<const uint32_t>();
    auto order = storage_.planes[Permutation].as<const uint32_t>();
    size_t start = starts[position];
    size_t end = starts[position + 1];
    if (end < start || end > g.tokens() || (!position && start)) {
      return Status::malformed;
    }
    for (size_t i = start; i < end; ++i) {
      uint32_t token = order[i];
      if (token >= g.tokens() || (i > start && order[i - 1] >= token)) {
        return Status::malformed;
      }
      bool active;
      uint32_t actual;
      Status status = resolve(token, active, actual);
      if (status != Status::ok || !active || actual != position) {
        return Status::malformed;
      }
      status = visitor(token);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status validate() const {
    if (!ready_) {
      return Status::wrong_order;
    }
    const auto& g = storage_.geometry;
    size_t visited = 0;
    for (size_t i = 0; i < g.config.positions; ++i) {
      Status status = visit(i, [&](uint32_t) {
        ++visited;
        return Status::ok;
      });
      if (status != Status::ok) {
        return status;
      }
    }
    size_t expected = 0;
    for (size_t t = 0; t < g.tokens(); ++t) {
      bool enabled;
      Status status = storage_.active(t, enabled);
      if (status != Status::ok) {
        return status;
      }
      expected += enabled;
    }
    if (visited != expected) {
      return Status::incomplete;
    }
    auto order = storage_.planes[Permutation].as<const uint32_t>();
    for (size_t i = visited; i < g.tokens(); ++i) {
      if (order[i] != UINT32_MAX) {
        return Status::malformed;
      }
    }
    return Status::ok;
  }

private:
  Storage storage_;
  bool ready_ = false;

  Status resolve(size_t token, bool& active, uint32_t& position) const {
    Status status = storage_.active(token, active);
    if (status != Status::ok || !active) {
      return status;
    }
    status = storage_.position(token, position);
    if (status == Status::ok) {
      position -= storage_.geometry.config.first_position;
    }
    return status;
  }
};

} // namespace aigpu::dnn::qkv

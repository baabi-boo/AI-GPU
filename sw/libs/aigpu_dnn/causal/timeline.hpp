// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::causal {

/// Compaction records both directions. The rank map is indexed by
/// physical time. Order and boundaries are indexed by compact rank.
/// A boundary of zero permits history from the previous call. Otherwise
/// it stores one plus the compact rank of the latest enabled reset.
struct Compact {
  static bool required(const Model& m) {
    return m.indexed();
  }

  static size_t tasks(const Model& m) {
    return m.config.batches;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    size_t tokens = data.model.config.tokens;
    auto rank = data.temporary(Ranks);
    auto time = data.temporary(Order);
    auto floor = data.temporary(Boundary);
    auto count = data.temporary(Length);
    for (size_t b = range.begin; b < range.end; ++b) {
      size_t index = 0;
      size_t current = 0;
      for (size_t t = 0; t < tokens; ++t) {
        size_t row = b * tokens + t;
        bool active;
        Status status = data.enabled(Model::Enabled, row, active);
        if (status != Status::ok) {
          return status;
        }
        if (rank.data) {
          rank[row] = active ? double(index) : -1;
        }
        if (!active) {
          continue;
        }
        size_t target = b * tokens + index;
        if (time.data) {
          time[target] = t;
        }
        if (floor.data) {
          bool restart;
          status = data.enabled(Model::Reset, row, restart);
          if (status != Status::ok) {
            return status;
          }
          if (restart) {
            current = index + 1;
          }
          floor[target] = current;
        }
        ++index;
      }
      if (count.data) {
        count[b] = index;
      }
    }
    return Status::ok;
  }
};

/// The logical sequence begins with M history values at indices [0,M).
/// Active inputs follow contiguously at [M,M+length). Logical indices
/// need no signed arithmetic even for very large dilation factors.
struct Point {
  size_t row = 0;
  size_t position = 0;
  size_t floor = 0;
  bool active = false;
};

class Timeline {
public:
  static Status open(const Data& data, size_t sequence, Timeline& result) {
    const auto& m = data.model;
    if (sequence >= m.config.batches) {
      return Status::invalid_argument;
    }
    Timeline axis;
    axis.history_ = m.history();
    axis.tokens_ = m.config.tokens;
    axis.base_ = sequence * axis.tokens_;
    axis.length_ = axis.tokens_;
    auto count = data.temporary(Length);
    if (count.data && !decode(count[sequence], axis.tokens_, axis.length_)) {
      return Status::malformed;
    }
    axis.ranks_ = data.temporary(Ranks).read_only();
    axis.order_ = data.temporary(Order).read_only();
    axis.boundaries_ = data.temporary(Boundary).read_only();
    result = axis;
    return Status::ok;
  }

  size_t length() const {
    return length_;
  }

  size_t stop() const {
    return length_ + history_;
  }

  size_t sequence() const {
    return base_ / tokens_;
  }

  /// A disabled output is represented by an inactive point. Consumers
  /// can zero it directly without computing the affine response.
  Status locate(size_t time, Point& point) const {
    if (time >= tokens_) {
      return Status::invalid_argument;
    }
    size_t rank = time;
    if (ranks_.data) {
      double value = ranks_[base_ + time];
      if (value == -1) {
        point = {base_ + time, 0, 0, false};
        return Status::ok;
      }
      if (!length_ || !decode(value, length_ - 1, rank)) {
        return Status::malformed;
      }
    }
    size_t limit;
    Status status = boundary(rank, limit);
    if (status == Status::ok) {
      point = {base_ + time, history_ + rank, limit, true};
    }
    return status;
  }

  Status physical(size_t logical, size_t& row) const {
    if (logical < history_ || logical >= stop()) {
      return Status::invalid_argument;
    }
    size_t rank = logical - history_;
    size_t time = rank;
    if (order_.data && !decode(order_[base_ + rank], tokens_ - 1, time)) {
      return Status::malformed;
    }
    row = base_ + time;
    return Status::ok;
  }

  /// A reset affects its own input's left padding and every following
  /// step until the next reset. Its own input remains visible.
  Status boundary(size_t rank, size_t& first) const {
    if (rank >= length_) {
      return Status::invalid_argument;
    }
    size_t value = 0;
    if (boundaries_.data && !decode(boundaries_[base_ + rank], rank + 1, value)) {
      return Status::malformed;
    }
    first = value ? history_ + (value - 1) : 0;
    return Status::ok;
  }

  Status final_boundary(size_t& first) const {
    if (!length_) {
      first = 0;
      return Status::ok;
    }
    return boundary(length_ - 1, first);
  }

private:
  size_t history_ = 0;
  size_t tokens_ = 1;
  size_t base_ = 0;
  size_t length_ = 0;
  Span<const double> ranks_;
  Span<const double> order_;
  Span<const double> boundaries_;

  static bool decode(double value, size_t upper, size_t& result) {
    if (!(value >= 0 && value <= upper)) {
      return false;
    }
    size_t index = static_cast<size_t>(value);
    if (double(index) != value) {
      return false;
    }
    result = index;
    return true;
  }
};

using Index = batch::Pass<Model, Compact>;

} // namespace aigpu::dnn::causal

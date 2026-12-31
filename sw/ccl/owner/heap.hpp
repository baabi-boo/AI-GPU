// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "accumulator.hpp"

#include <aigpu/ccl/owner.h>

namespace aigpu::ccl::owner::selection {

using Pair = aigpuCclOwnerPair;

inline bool stronger(const Pair& left, const Pair& right) {
  if (left.score == right.score) {
    return left.row < right.row;
  }
  return left.score > right.score;
}

inline Pair missing() {
  return {-1, arithmetic::unpack(UINT64_C(0xfff0000000000000))};
}

inline void exchange(Pair& left, Pair& right) {
  Pair copy = left;
  left = right;
  right = copy;
}

/// A persistent weakest-first heap in the reply workspace of one
/// query. Grow and replace maintain that order until the final tile.
class Heap {
public:
  Heap(Pair* data, uint32_t capacity, uint32_t count)
      : data_(data)
      , capacity_(capacity)
      , count_(count) {}

  // Return whether a previously retained candidate was displaced.
  bool offer(Pair value) {
    if (count_ < capacity_) {
      auto position = count_++;
      while (position) {
        auto parent = (position - 1) / 2;
        if (!stronger(data_[parent], value)) {
          break;
        }
        data_[position] = data_[parent];
        position = parent;
      }
      data_[position] = value;
      return false;
    }
    if (!stronger(value, data_[0])) {
      return false;
    }
    data_[0] = value;
    down(count_);
    return true;
  }

  void finish() {
    for (uint32_t length = count_; length > 1; --length) {
      exchange(data_[0], data_[length - 1]);
      down(length - 1);
    }
    for (uint32_t position = count_; position < capacity_; ++position) {
      data_[position] = missing();
    }
  }

  uint32_t count() const {
    return count_;
  }

private:
  void down(uint32_t length) {
    uint32_t position = 0;
    auto value = data_[position];
    for (uint32_t child = 1; child < length; child = 2 * position + 1) {
      if (child + 1 < length && stronger(data_[child], data_[child + 1])) {
        ++child;
      }
      if (!stronger(value, data_[child])) {
        break;
      }
      data_[position] = data_[child];
      position = child;
    }
    data_[position] = value;
  }

  Pair* data_;
  uint32_t capacity_;
  uint32_t count_;
};

} // namespace aigpu::ccl::owner::selection

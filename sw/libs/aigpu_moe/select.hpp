// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tape.hpp"

namespace aigpu::moe::detail {

/// A worst-first heap lets selection keep only k items. Reusing the
/// heap for in-place sorting gives descending rank in the final array.
template <typename Item, typename Better>
void sift(Item* items, size_t count, size_t start, Better better) {
  Item value = items[start];
  while (start < count / 2) {
    size_t child = start * 2 + 1;
    if (child + 1 < count && better(items[child], items[child + 1])) {
      ++child;
    }
    if (!better(value, items[child])) {
      break;
    }
    items[start] = items[child];
    start = child;
  }
  items[start] = value;
}

template <typename Item, typename Better>
void sort(Item* items, size_t count, Better better) {
  for (size_t i = count / 2; i > 0; --i) {
    sift(items, count, i - 1, better);
  }
  while (count > 1) {
    --count;
    Item worst = items[0];
    items[0] = items[count];
    items[count] = worst;
    sift(items, count, 0, better);
  }
}

class Best {
public:
  Best(Candidate* data, size_t limit)
      : data_(data), limit_(limit) {}

  void add(double score, size_t index) {
    Candidate item{score, static_cast<uint32_t>(index)};
    if (count_ == limit_) {
      if (item.better(data_[0])) {
        data_[0] = item;
        sift(data_, count_, 0, better);
      }
      return;
    }
    size_t child = count_++;
    while (child) {
      size_t parent = (child - 1) / 2;
      if (!data_[parent].better(item)) {
        break;
      }
      data_[child] = data_[parent];
      child = parent;
    }
    data_[child] = item;
  }

  Status finish() {
    if (count_ != limit_) {
      return Status::incomplete;
    }
    sort(data_, count_, better);
    return Status::ok;
  }

private:
  Candidate* data_;
  size_t limit_;
  size_t count_ = 0;

  static bool better(Candidate first, Candidate second) {
    return first.better(second);
  }
};

/// A streaming group reduction tracks the top two values, including
/// repeated equal scores at distinct expert IDs.
struct Pair {
  double first = -__builtin_huge_val();
  double second = -__builtin_huge_val();

  void add(double value) {
    if (value >= first) {
      second = first;
      first = value;
    } else if (value > second) {
      second = value;
    }
  }
};

} // namespace aigpu::moe::detail

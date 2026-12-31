// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::decode::detail {

/// Blank-ending and label-ending masses must remain separate across
/// frames. Appending a second instance of the last symbol consumes
/// only the blank-ending mass.
struct Candidate {
  Path blank;
  Path label;
  size_t node = 0;
  uint32_t symbol = 0;
  uint64_t order = 0;
  bool extension = false;

  Path total() const {
    Path sum = blank;
    sum.join(label);
    return sum;
  }

  bool better(const Candidate& other) const {
    Path a = total();
    Path b = other.total();
    if (a.greater(b)) {
      return true;
    }
    if (b.greater(a)) {
      return false;
    }
    return order < other.order;
  }
};

/// Only algorithm-owned slots are read here. The active frontier,
/// continuations, shortlist and ranking heap share the same format.
struct Table {
  double* data;
  static_assert(Model::candidate_words == 8);

  Candidate get(size_t slot) const {
    auto* p = data + Model::candidate_words * slot;
    return {Path::load(p), Path::load(p + 2), static_cast<size_t>(p[4]),
            static_cast<uint32_t>(p[5]), static_cast<uint64_t>(p[6]), p[7] != 0};
  }

  void set(size_t slot, const Candidate& item) const {
    auto* p = data + Model::candidate_words * slot;
    item.blank.store(p);
    item.label.store(p + 2);
    p[4] = static_cast<double>(item.node);
    p[5] = item.symbol;
    p[6] = static_cast<double>(item.order);
    p[7] = item.extension;
  }
};

/// A bounded heap with the weakest candidate at the root. The count
/// of possible extensions can be much larger than the beam width.
class Cut {
public:
  Cut(double* data, size_t limit)
      : table_{data}, limit_(limit) {}

  void offer(const Candidate& item) {
    if (!limit_ || !item.total().reachable()) {
      return;
    }
    if (count_ == limit_) {
      if (item.better(table_.get(0))) {
        replace(item, count_);
      }
      return;
    }
    size_t at = count_++;
    while (at) {
      size_t parent = (at - 1) / 2;
      Candidate above = table_.get(parent);
      if (!above.better(item)) {
        break;
      }
      table_.set(at, above);
      at = parent;
    }
    table_.set(at, item);
  }

  size_t size() const {
    return count_;
  }

  Candidate get(size_t position) const {
    return table_.get(position);
  }

  /// Finish heap sort in place, producing descending rank order.
  void finish() {
    for (size_t end = count_; end > 1; --end) {
      Candidate weakest = table_.get(0);
      replace(table_.get(end - 1), end - 1);
      table_.set(end - 1, weakest);
    }
  }

private:
  Table table_;
  size_t count_ = 0;
  size_t limit_;

  void replace(const Candidate& item, size_t limit) {
    size_t at = 0;
    while (at < limit / 2) {
      size_t index = 2 * at + 1;
      Candidate child = table_.get(index);
      if (index + 1 < limit) {
        Candidate right = table_.get(index + 1);
        if (child.better(right)) {
          child = right;
          ++index;
        }
      }
      if (!item.better(child)) {
        break;
      }
      table_.set(at, child);
      at = index;
    }
    table_.set(at, item);
  }
};

} // namespace aigpu::dnn::decode::detail

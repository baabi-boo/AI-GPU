// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "sequence.hpp"

namespace aigpu::dnn::soft_dtw::detail {

/// Alternating prefix rows include a sentinel column. The sole
/// reached cell of row zero is the origin, so the first real
/// transition must be diagonal and pays no gap penalty.
struct PrefixRow {
  double* values;
  size_t columns;

  static constexpr size_t stride(size_t capacity) {
    return 3*(capacity+1);
  }

  void clear() const {
    for (size_t j = 0; j <= columns; ++j) {
      Cost{}.store(values+3*j);
    }
  }

  void set(size_t j, const Cost& value) const {
    value.store(values+3*j);
  }

  Status get(size_t j, Cost& value) const {
    if (j > columns) {
      return Status::invalid_argument;
    }
    return Cost::load(values+3*j, value);
  }
};

class Lattice {
public:
  explicit Lattice(const Sequence& sequence)
    : item_(sequence), previous_{item_.block(Prefix), item_.right},
      current_{previous_.values + PrefixRow::stride(item_.cfg.right_frames), item_.right},
      transitions_(item_.block(Branches)) {}

  Lattice(const Sequence&&) = delete;

  Status run() {
    previous_.clear();
    previous_.set(0, {{}, true});
    for (size_t i = 0; i < item_.left; ++i) {
      current_.clear();
      for (size_t j = 0; j < item_.right; ++j) {
        bool allowed;
        Status status = item_.permitted(i, j, allowed);
        if (status == Status::ok && allowed) {
          status = extend(i, j);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      PrefixRow saved = previous_;
      previous_ = current_;
      current_ = saved;
    }
    Cost loss;
    auto status = previous_.get(item_.right, loss);
    if (status != Status::ok) {
      return status;
    }
    if (!loss.reached && !item_.model.has(AIGPU_DTW_ZERO_INFINITY)) {
      return Status::invalid_argument;
    }
    loss.store(item_.block(Costs));
    return Status::ok;
  }

private:
  Status extend(size_t i, size_t j) {
    Cost predecessors[3];
    auto status = previous_.get(j, predecessors[0]);
    if (status == Status::ok) {
      status = previous_.get(j+1, predecessors[1]);
    }
    if (status == Status::ok) {
      status = current_.get(j, predecessors[2]);
    }
    if (status != Status::ok) {
      return status;
    }
    predecessors[1] = predecessors[1].penalized(item_.penalty[0]);
    predecessors[2] = predecessors[2].penalized(item_.penalty[1]);
    Cost next;
    Transition edge;
    status = combine(predecessors, item_.gamma, next, edge);
    if (status != Status::ok || !next.reached) {
      return status;
    }
    next.value.merge(item_.distance(i, j));
    if (!next.value.valid()) {
      return Status::overflow;
    }
    current_.set(j+1, next);
    if (transitions_) {
      edge.store(transitions_ + 4*item_.cell(i, j));
    }
    return Status::ok;
  }

  const Sequence& item_;
  PrefixRow previous_;
  PrefixRow current_;
  double* transitions_;
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Sequence item(data, b);
      auto status = item.open();
      if (status == Status::ok) {
        status = Lattice(item).run();
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::soft_dtw::detail

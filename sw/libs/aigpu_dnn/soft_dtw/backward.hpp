// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::dnn::soft_dtw::detail {

/// Distances appear once per visited cell. Gap penalties belong
/// instead to the edges arriving at the cell. A conditional transition
/// supplies the three disjoint predecessor flows and local entropy.
class Gradients {
public:
  explicit Gradients(const Sequence& item)
    : item_(item), left_(item.sums(LeftSums)), right_(item.sums(RightSums)),
      metric_(item.sums(MetricSums)), gaps_(item.sums(GapSums)),
      gamma_(item.sums(GammaSums)), upstream_(item.upstream()*item.weight()) {}

  Gradients(const Sequence&&) = delete;

  void clear() const {
    left_.clear();
    right_.clear();
    metric_.clear();
    gaps_.clear();
    gamma_.clear();
  }

  void edge(const Transition& transition, Total visits) const {
    if (gamma_.base) {
      gamma_.add(0, scaled(visits, -transition.entropy));
    }
    if (gaps_.base) {
      gaps_.add(0, product(visits, transition.mass(1)));
      gaps_.add(1, product(visits, transition.mass(2)));
    }
  }

  void cell(size_t i, size_t j, Total visits) const {
    if (!left_.base && !right_.base && !metric_.base) {
      return;
    }
    size_t width = item_.cfg.features;
    for (size_t d = 0; d < width; ++d) {
      Total delta = item_.delta(i, j, d);
      if (metric_.base) {
        metric_.add(d, product(visits, item_.component(delta)));
      }
      if (left_.base || right_.base) {
        Total weighted = scaled(product(visits, item_.slope(delta)), item_.metric(d));
        left_.add(i*width+d, weighted);
        right_.add(j*width+d, {-weighted.high, -weighted.low});
      }
    }
  }

  Status finish(Metrics& metrics) const {
    auto status = publish(left_, DLeft, metrics);
    if (status == Status::ok) {
      status = publish(right_, DRight, metrics);
    }
    return status;
  }

private:
  Status publish(Sums sums, size_t slot, Metrics& metrics) const {
    for (size_t i = 0; i < sums.size; ++i) {
      auto value = scaled(sums.get(i), upstream_);
      auto status = item_.data.write(slot, item_.batch*sums.size+i, value.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  const Sequence& item_;
  Sums left_;
  Sums right_;
  Sums metric_;
  Sums gaps_;
  Sums gamma_;
  double upstream_;
};

/// The incoming row receives diagonal and vertical contributions.
/// Horizontal predecessors stay in the current row and are visited
/// later in this descending sweep. No other example writes either row.
class Occupancy {
public:
  explicit Occupancy(const Sequence& item)
    : item_(item), current_{item.block(Suffix), size_t(item.cfg.right_frames)+1},
      prior_{current_.base + 2*current_.size, current_.size}, derivatives_(item) {}

  Occupancy(const Sequence&&) = delete;

  Status run(Metrics& metrics) {
    Cost cost;
    auto status = Cost::load(item_.block(Costs), cost);
    if (status != Status::ok) {
      return status;
    }
    derivatives_.clear();
    current_.clear();
    if (cost.reached && item_.left && item_.right) {
      current_.add(item_.right, {1, 0});
    }
    for (size_t row = item_.cfg.left_frames; row > 0; --row) {
      size_t i = row-1;
      prior_.clear();
      for (size_t column = item_.cfg.right_frames; column > 0; --column) {
        size_t j = column-1;
        Total visits;
        if (i < item_.left && j < item_.right) {
          visits = current_.get(column);
          if (visits.value()) {
            status = propagate(i, j, visits);
            if (status != Status::ok) {
              return status;
            }
          }
        }
        if (item_.model.has(AIGPU_DTW_ALIGNMENT)) {
          status = item_.data.write(Alignment, item_.global(i, j), visits.value(), metrics);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      if (i < item_.left) {
        auto swap = prior_;
        prior_ = current_;
        current_ = swap;
      }
    }
    return derivatives_.finish(metrics);
  }

private:
  Status propagate(size_t i, size_t j, Total visits) const {
    if (!visits.valid() || visits.value() < 0) {
      return Status::malformed;
    }
    Transition transition;
    auto source = item_.block(Branches) + 4*item_.cell(i, j);
    Status status = Transition::load(source, transition);
    if (status != Status::ok) {
      return status;
    }
    derivatives_.cell(i, j, visits);
    derivatives_.edge(transition, visits);
    prior_.add(j, product(visits, transition.mass(0)));
    prior_.add(j+1, product(visits, transition.mass(1)));
    current_.add(j, product(visits, transition.mass(2)));
    return Status::ok;
  }

  const Sequence& item_;
  Sums current_;
  Sums prior_;
  Gradients derivatives_;
};

struct Backward {
  static bool required(const Model& model) {
    return model.reverse();
  }

  static size_t tasks(const Model& model) {
    return model.config.batches;
  }

  static size_t elements(const Model& model) {
    return model.count(Alignment)+model.count(DLeft)+model.count(DRight);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    for (size_t b = range.begin; b < range.end; ++b) {
      Sequence item(data, b);
      auto status = item.open();
      if (status == Status::ok) {
        status = Occupancy(item).run(metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::soft_dtw::detail

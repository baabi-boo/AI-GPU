// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "map.hpp"

namespace aigpu::moe {

struct alignas(8) Token {
  uint64_t epoch = 0;
  uint32_t token = none;
  uint32_t active = 0;
  double maximum = 0;
  double inverse = 0;
  double log_mass = 0;
  double normalizer = 0;
  double selected = 0;
  double retained = 0;
  double entropy = 0;

  double partition() const {
    return active ? maximum + log_mass : 0;
  }

  double softmax(double x) const {
    return inverse * exp(x - maximum);
  }

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || token != index) {
      return Status::wrong_order;
    }
    if (!active) {
      return maximum || inverse || log_mass || normalizer || selected || retained || entropy
                 ? Status::malformed : Status::ok;
    }
    if (active != 1 || !__builtin_isfinite(maximum) || !__builtin_isfinite(inverse)
        || !__builtin_isfinite(log_mass) || log_mass < 0
        || !__builtin_isfinite(normalizer) || !__builtin_isfinite(selected)
        || !__builtin_isfinite(retained) || !__builtin_isfinite(entropy)
        || inverse <= 0 || inverse > 1 || normalizer <= 0 || selected < 0
        || retained < 0 || entropy < 0) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// The token pass owns the expert choice. The capacity pass owns its
/// ordinal within that expert, including the overflow suffix.
struct alignas(8) Bid {
  double score = 0;
  float logit = 0;
  uint32_t choice = none;
  uint32_t ordinal = none;
  uint32_t reserved = 0;

  bool chosen() const {
    return choice != none;
  }

  Status check(const Spec& spec, const Token& state) const {
    if (reserved || !__builtin_isfinite(score) || !kernels::finite(logit)
        || score < 0 || score > 1 || (!state.active && (logit || score || chosen()))
        || (chosen() && choice >= spec.top)) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Load {
  uint64_t epoch = 0;
  uint32_t expert = none;
  uint32_t requested = 0;
  double probability = 0;

  Status check(const Spec& spec, size_t index) const {
    if (epoch != spec.epoch || expert != index) {
      return Status::wrong_order;
    }
    if (requested > spec.tokens || !__builtin_isfinite(probability) || probability < 0) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

struct alignas(8) Candidate {
  double score = 0;
  uint32_t index = none;
  uint32_t reserved = 0;

  bool better(const Candidate& other) const {
    return score > other.score || (score == other.score && index < other.index);
  }
};

/// The training tape adds one bid per logit, one prefix state per
/// token and one load measurement per expert to the packed map.
struct alignas(8) Tape {
  Map map;
  Buffer states;
  Buffer bids;
  Buffer loads;

  const Spec& spec() const & {
    return map.spec;
  }

  const Spec& spec() const && = delete;

  bool overlaps(Region region) const {
    return map.overlaps(region) || states.region().overlaps(region)
        || bids.region().overlaps(region) || loads.region().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Token>(states, spec().tokens);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Bid>(bids, spec().scores());
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Load>(loads, spec().experts);
    if (status != Status::ok) {
      return status;
    }
    Buffer extra[] = {states, bids, loads};
    for (Buffer field : extra) {
      if (map.overlaps(field.region())) {
        return Status::overlap;
      }
    }
    return distinct(extra);
  }
};

/// During construction candidates are stored in token order and
/// admission lists in expert order. Neither is needed for training.
struct alignas(8) Workspace {
  Tape tape;
  Buffer candidates;
  Buffer orders;

  const Spec& spec() const & {
    return tape.spec();
  }

  const Spec& spec() const && = delete;

  bool overlaps(Region region) const {
    return tape.overlaps(region) || candidates.region().overlaps(region)
        || orders.region().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check() const {
    Status status = tape.check();
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<Candidate>(candidates, spec().candidates());
    if (status != Status::ok) {
      return status;
    }
    status = dnn::records<uint32_t>(orders, spec().scores());
    if (status != Status::ok) {
      return status;
    }
    if (tape.overlaps(candidates.region()) || tape.overlaps(orders.region())
        || candidates.region().overlaps(orders.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

/// Partition a record array into worker-owned intervals and account
/// for one successful metadata record per completed index.
template <typename Function>
Status records(size_t count, size_t workers, size_t worker, Metrics& metrics, Function apply) {
  kernels::Interval range;
  Status status = kernels::partition(count, workers, worker, range);
  if (status != Status::ok) {
    return status;
  }
  for (size_t i = range.begin; i < range.end; ++i) {
    status = apply(i);
    if (status != Status::ok) {
      return status;
    }
  }
  metrics.elements += range.end - range.begin;
  return Status::ok;
}

static_assert(sizeof(Token) == 72 && sizeof(Bid) == 24 && sizeof(Load) == 24);
static_assert(sizeof(Candidate) == 16 && sizeof(Tape) == 160 && sizeof(Workspace) == 192);

} // namespace aigpu::moe

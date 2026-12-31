// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "segments.hpp"

namespace aigpu::moe {

struct Regularization {
  float balance = 0;
  float z = 0;

  Status check() const {
    if (!kernels::finite(balance) || !kernels::finite(z)) {
      return Status::nonfinite;
    }
    return balance >= 0 && z >= 0 ? Status::ok : Status::invalid_argument;
  }

  double loss(const Summary& summary) const {
    return balance * summary.balance + z * summary.z_loss;
  }

  double loss(const Objective& objective) const {
    return balance * objective.balance + z * objective.z_loss;
  }
};

namespace detail {

/// Store the weighted mean as a deviation from the largest-probability
/// contribution. A single dominant expert can round to probability one
/// while the remaining probabilities still have significant gradients.
class Center {
public:
  void add(double mass, double value) {
    if (mass > largest_) {
      deviation_.add(total_.value() * (anchor_ - value));
      largest_ = mass;
      anchor_ = value;
    }
    deviation_.add(mass * (value - anchor_));
    total_.add(mass);
  }

  double apply(double value) const {
    return largest_ ? (value - anchor_) - deviation_.value() / total_.value() : 0;
  }

private:
  double largest_ = 0;
  double anchor_ = 0;
  dnn::Total total_;
  dnn::Total deviation_;
};

struct Lane {
  double upstream = 0;
  double probability = 0;
  double demand = 0;
  double frequency = 0;
};

/// The row's coefficients are derivatives of either the batch objective
/// or the weighted mean of sequence objectives. Their shared derivative
/// uses pre-capacity demand and excludes disabled tokens.
struct Factors {
  const Load* loads = nullptr;
  double balance = 0;
  double z = 0;

  Status open(const Tape& tape, const Local& local, size_t token, Regularization penalty) {
    const auto& spec = tape.spec();
    size_t active;
    double factor = 1;
    if (local.absent()) {
      active = tape.map.summary.as<const Summary>()[0].active;
      loads = tape.loads.as<const Load>().data;
    } else {
      auto summaries = local.summaries.as<const SequenceSummary>();
      size_t first = 0;
      size_t last = local.count;
      while (first < last) {
        size_t probe = first + (last - first) / 2;
        if (summaries[probe].end <= token) {
          first = probe + 1;
        } else {
          last = probe;
        }
      }
      if (first == local.count) {
        return Status::incomplete;
      }
      const auto& item = summaries[first];
      Status status = item.check(spec, first);
      if (status != Status::ok) {
        return status;
      }
      const auto& objective = local.objective.as<const Objective>()[0];
      status = objective.check(spec, local.count);
      if (status != Status::ok) {
        return status;
      }
      if (token < item.first || token >= item.end || item.weight > objective.weight) {
        return Status::malformed;
      }
      active = item.active;
      factor = objective.weight ? item.weight / objective.weight : 0;
      loads = local.loads.as<const Load>().data + first * spec.experts;
    }
    balance = active ? factor * penalty.balance * spec.experts / active / active / spec.top : 0;
    z = active ? factor * 2 * penalty.z / active : 0;
    return Status::ok;
  }
};

/// One token's Jacobian-vector product. The discrete top-k and
/// capacity decisions are held fixed throughout this differentiation.
class Pullback {
public:
  Pullback(const Tape& tape, const Reader& reader, const tensor::Reader* gradient,
           Factors factors)
      : tape_(tape), reader_(reader), gradient_(gradient), loads_(factors.loads),
        balance_(factors.balance), z_(factors.z) {}

  Status row(size_t index, dnn::RowWriter<1>& output, Metrics& metrics) const {
    const auto& spec = tape_.spec();
    const auto& state = tape_.states.as<const Token>()[index];
    Status status = state.check(spec, index);
    if (status != Status::ok) {
      return status;
    }
    status = output.start(index);
    if (status != Status::ok) {
      return status;
    }
    if (!state.active) {
      for (size_t e = 0; e < spec.experts; ++e) {
        status = output.push({0}, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      return output.finish();
    }
    const auto* bids = tape_.bids.as<const Bid>().data + index * spec.experts;
    Center route;
    Center loads;
    bool independent = spec.scoring == Scoring::sigmoid && spec.normalize == Normalize::off;
    if ((!independent && gradient_) || balance_) {
      for (size_t e = 0; e < spec.experts; ++e) {
        Lane lane;
        status = read(state, bids[e], e, lane);
        if (status != Status::ok) {
          return status;
        }
        route.add(lane.probability, lane.upstream);
        loads.add(lane.frequency, lane.demand);
      }
    }
    double partition = state.partition();
    for (size_t e = 0; e < spec.experts; ++e) {
      const auto& bid = bids[e];
      Lane lane;
      status = read(state, bid, e, lane);
      if (status != Status::ok) {
        return status;
      }
      double derivative = 0;
      if (gradient_) {
        double centered = independent ? lane.upstream : route.apply(lane.upstream);
        derivative = spec.scale * lane.probability * centered;
      }
      if (balance_) {
        derivative += balance_ * lane.frequency * loads.apply(lane.demand);
      }
      if (spec.scoring == Scoring::sigmoid) {
        derivative *= sigmoid(-double(bid.logit));
      }
      if (z_) {
        derivative += z_ * partition * state.softmax(bid.logit);
      }
      float value;
      status = dnn::narrow(derivative, value);
      if (status != Status::ok) {
        return status;
      }
      status = output.push({value}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return output.finish();
  }

private:
  const Tape& tape_;
  const Reader& reader_;
  const tensor::Reader* gradient_;
  const Load* loads_;
  double balance_ = 0;
  double z_ = 0;

  Status read(const Token& state, const Bid& bid, size_t expert, Lane& result) const {
    const auto& spec = tape_.spec();
    Status status = bid.check(spec, state);
    if (status != Status::ok) {
      return status;
    }
    if (balance_) {
      const auto& load = loads_[expert];
      status = load.check(spec, expert);
      if (status != Status::ok) {
        return status;
      }
      result.demand = load.requested;
      result.frequency = bid.score / state.normalizer;
    }
    if (!gradient_) {
      return Status::ok;
    }
    bool accepted = false;
    if (bid.chosen()) {
      Assignment assignment;
      status = reader_.lookup(state.token, bid.choice, assignment);
      if (status != Status::ok) {
        return status;
      }
      if (assignment.expert != expert || bid.ordinal >= spec.tokens
          || assignment.accepted() != (bid.ordinal < spec.per_expert())) {
        return Status::wrong_order;
      }
      accepted = assignment.accepted();
      if (accepted) {
        float value;
        status = gradient_->read(state.token, bid.choice, value);
        if (status != Status::ok) {
          return status;
        }
        result.upstream = value;
      }
    }
    if (spec.normalize == Normalize::off) {
      result.probability = bid.score;
    } else if (spec.normalize == Normalize::selected && bid.chosen()) {
      if (!(state.selected > 0)) {
        return Status::malformed;
      }
      result.probability = bid.score / state.selected;
    } else if (spec.normalize == Normalize::accepted && accepted) {
      if (!(state.retained > 0)) {
        return Status::malformed;
      }
      result.probability = bid.score / state.retained;
    }
    return result.probability >= 0 && result.probability <= 1 ? Status::ok : Status::malformed;
  }
};

} // namespace detail

struct alignas(8) RouterGradient {
  Tape tape;
  Tensor upstream;
  Tensor output;
  Regularization regularization;
  Local local{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return tape.overlaps(region) || upstream.overlaps(region)
        || output.overlaps(region) || local.overlaps(region);
  }

  Status check() const {
    Status status = tape.check();
    if (status != Status::ok) {
      return status;
    }
    status = regularization.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& spec = tape.spec();
    if (!upstream.absent()) {
      status = dnn::require_shape(upstream, spec.tokens, spec.top);
      if (status != Status::ok) {
        return status;
      }
    } else if (!regularization.balance && !regularization.z) {
      return Status::invalid_argument;
    }
    status = dnn::require_shape(output, spec.tokens, spec.experts, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    if (!local.absent()) {
      status = local.check(tape);
      if (status != Status::ok) {
        return status;
      }
    }
    if (tape.overlaps(output) || output.overlaps(upstream) || local.overlaps(output)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Reader routes;
    Status status = Reader::open(tape.map, routes);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader gradient;
    if (!upstream.absent()) {
      status = tensor::Reader::open(upstream, gradient);
      if (status != Status::ok) {
        return status;
      }
    }
    dnn::RowWriter<1> writer;
    status = writer.open({{&output}});
    if (status != Status::ok) {
      return status;
    }
    kernels::Interval rows;
    status = kernels::partition(output.rows, workers, worker, rows);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = rows.begin; i < rows.end; ++i) {
      detail::Factors factors;
      status = factors.open(tape, local, i, regularization);
      if (status != Status::ok) {
        return status;
      }
      detail::Pullback backward(tape, routes, upstream.absent() ? nullptr : &gradient, factors);
      status = backward.row(i, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using RouterGradientLaunch = tensor::Launch<RouterGradient>;

} // namespace aigpu::moe

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "select.hpp"

namespace aigpu::moe {

/// Each expert owns a disjoint column of bids and one independent
/// admission list. Sorting is unnecessary for token-order capacity.
struct alignas(8) Admit {
  Workspace workspace;

  size_t elements() const {
    return workspace.spec().experts;
  }

  bool overlaps(Region region) const {
    return workspace.overlaps(region);
  }

  Status check() const {
    return workspace.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    return records(elements(), workers, worker, metrics, [&](size_t expert) {
      return plan(expert);
    });
  }

private:
  Status plan(size_t expert) const {
    const auto& spec = workspace.spec();
    auto states = workspace.tape.states.as<const Token>();
    auto bids = workspace.tape.bids.as<Bid>();
    uint32_t* order = workspace.orders.as<uint32_t>().data + expert * spec.tokens;
    Load load{spec.epoch, static_cast<uint32_t>(expert)};
    dnn::Total probability;
    for (size_t token = 0; token < spec.tokens; ++token) {
      const auto& state = states[token];
      Status status = state.check(spec, token);
      if (status != Status::ok) {
        return status;
      }
      const auto& bid = bids[spec.entry(token, expert)];
      status = bid.check(spec, state);
      if (status != Status::ok) {
        return status;
      }
      if (state.active) {
        probability.add(bid.score / state.normalizer);
      }
      if (bid.chosen()) {
        order[load.requested++] = static_cast<uint32_t>(token);
      }
    }
    if (spec.priority != Priority::token) {
      detail::sort(order, load.requested, [&](uint32_t a, uint32_t b) {
        const auto& first = bids[spec.entry(a, expert)];
        const auto& second = bids[spec.entry(b, expert)];
        if (spec.priority == Priority::choice && first.choice != second.choice) {
          return first.choice < second.choice;
        }
        if (spec.priority == Priority::probability && first.score != second.score) {
          return first.score > second.score;
        }
        return a < b;
      });
    }
    for (uint32_t i = 0; i < load.requested; ++i) {
      bids[spec.entry(order[i], expert)].ordinal = i;
    }
    load.probability = probability.value();
    workspace.tape.loads.as<Load>()[expert] = load;
    return Status::ok;
  }
};

/// Compact aligned ranges are built from the post-capacity counts.
/// Load and balance statistics always refer to the pre-drop traffic.
struct alignas(8) Prefix {
  Tape tape;

  size_t elements() const {
    return 1;
  }

  bool overlaps(Region region) const {
    return tape.overlaps(region);
  }

  Status check() const {
    return tape.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    return records(elements(), workers, worker, metrics, [&](size_t) {
      Summary result;
      result.epoch = tape.spec().epoch;
      Status status = population(result);
      if (status != Status::ok) {
        return status;
      }
      status = assign(result);
      if (status != Status::ok) {
        return status;
      }
      status = result.check(tape.spec());
      if (status == Status::ok) {
        tape.map.summary.as<Summary>()[0] = result;
      }
      return status;
    });
  }

private:
  Status population(Summary& result) const {
    auto states = tape.states.as<const Token>();
    dnn::Total z;
    dnn::Total entropy;
    for (size_t token = 0; token < tape.spec().tokens; ++token) {
      const Token& state = states[token];
      Status status = state.check(tape.spec(), token);
      if (status != Status::ok) {
        return status;
      }
      if (state.active) {
        ++result.active;
        double partition = state.partition();
        z.add(partition * partition);
        entropy.add(state.entropy);
      }
    }
    if (result.active) {
      result.z_loss = z.value() / result.active;
      result.entropy = entropy.value() / result.active;
    }
    result.requested = result.active * tape.spec().top;
    return Status::ok;
  }

  Status assign(Summary& result) const {
    const auto& spec = tape.spec();
    auto loads = tape.loads.as<const Load>();
    auto ranges = tape.map.ranges.as<Range>();
    size_t requests = 0;
    dnn::Total balance;
    for (uint32_t e = 0; e < spec.experts; ++e) {
      const Load& load = loads[e];
      Status status = load.check(spec, e);
      if (status != Status::ok) {
        return status;
      }
      if (load.requested > result.active || load.requested > result.requested - requests) {
        return Status::malformed;
      }
      size_t count = kernels::minimum<size_t>(spec.per_expert(), load.requested);
      size_t stride;
      if (!kernels::checked_align(count, spec.alignment, stride)) {
        return Status::overflow;
      }
      if (stride > spec.rows() - result.padded) {
        return Status::malformed;
      }
      ranges[e] = {spec.epoch, e, result.padded, static_cast<uint32_t>(count),
                   static_cast<uint32_t>(stride)};
      result.padded += stride;
      result.accepted += count;
      result.used += count != 0;
      requests += load.requested;
      result.peak = kernels::maximum(result.peak, load.requested);
      balance.add(load.probability * load.requested);
    }
    if (requests != result.requested) {
      return Status::incomplete;
    }
    if (result.active) {
      result.balance = spec.experts * balance.value() / result.requested / result.active;
    }
    return Status::ok;
  }
};

using AdmitLaunch = tensor::Launch<Admit>;
using PrefixLaunch = tensor::Launch<Prefix>;

} // namespace aigpu::moe

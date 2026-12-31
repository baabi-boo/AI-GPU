// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "segments.hpp"

namespace aigpu::moe {

/// Sequence-level auxiliary loss uses the local request frequency
/// and local mean gate distribution. Capacity remains global.
struct alignas(8) Measure {
  Tape tape;
  Sequences sequences;
  Local output;

  size_t elements() const {
    return sequences.count;
  }

  bool overlaps(Region region) const {
    return tape.overlaps(region) || sequences.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = output.check(tape);
    if (status != Status::ok) {
      return status;
    }
    status = sequences.check();
    if (status != Status::ok) {
      return status;
    }
    if (sequences.count != output.count) {
      return Status::invalid_shape;
    }
    if (output.overlaps(sequences.offsets.region()) || output.overlaps(sequences.weights.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    return records(elements(), workers, worker, metrics, [&](size_t sequence) {
      SequenceSummary summary;
      Status status = distribution(sequence, summary);
      if (status == Status::ok) {
        status = balance(summary);
      }
      if (status == Status::ok) {
        status = summary.check(tape.spec(), sequence);
      }
      if (status == Status::ok) {
        output.summaries.as<SequenceSummary>()[sequence] = summary;
      }
      return status;
    });
  }

private:
  Status distribution(size_t sequence, SequenceSummary& result) const {
    const auto& spec = tape.spec();
    auto bounds = sequences.offsets.as<const uint32_t>();
    result.epoch = spec.epoch;
    result.sequence = static_cast<uint32_t>(sequence);
    result.first = bounds[sequence];
    result.end = bounds[sequence + 1];
    if (result.first > result.end || result.end > spec.tokens
        || (!sequence && result.first) || (sequence + 1 == sequences.count && result.end != spec.tokens)) {
      return Status::malformed;
    }
    double weight = sequences.weights.absent() ? 1 : sequences.weights.as<const float>()[sequence];
    if (!__builtin_isfinite(weight) || weight < 0) {
      return Status::malformed;
    }
    auto states = tape.states.as<const Token>();
    dnn::Total z;
    dnn::Total entropy;
    for (size_t i = result.first; i < result.end; ++i) {
      Status status = states[i].check(spec, i);
      if (status != Status::ok) {
        return status;
      }
      if (states[i].active) {
        ++result.active;
        double partition = states[i].partition();
        z.add(partition * partition);
        entropy.add(states[i].entropy);
      }
    }
    if (result.active) {
      result.weight = weight;
      result.z_loss = z.value() / result.active;
      result.entropy = entropy.value() / result.active;
    }
    return Status::ok;
  }

  Status balance(SequenceSummary& result) const {
    const auto& spec = tape.spec();
    auto states = tape.states.as<const Token>();
    auto bids = tape.bids.as<const Bid>();
    Load* loads = output.loads.as<Load>().data + size_t(result.sequence) * spec.experts;
    dnn::Total demand;
    uint64_t requested = 0;
    for (uint32_t e = 0; e < spec.experts; ++e) {
      Load load{spec.epoch, e};
      dnn::Total mass;
      for (size_t i = result.first; i < result.end; ++i) {
        const auto& state = states[i];
        if (!state.active) {
          continue;
        }
        const auto& bid = bids[spec.entry(i, e)];
        Status status = bid.check(spec, state);
        if (status != Status::ok) {
          return status;
        }
        load.requested += bid.chosen();
        mass.add(bid.score / state.normalizer);
      }
      load.probability = mass.value();
      loads[e] = load;
      requested += load.requested;
      demand.add(load.requested * load.probability);
    }
    if (requested != size_t(result.active) * spec.top) {
      return Status::incomplete;
    }
    if (requested) {
      result.balance = spec.experts * demand.value() / requested / result.active;
    }
    return Status::ok;
  }
};

/// Normalize by the sum of weights of nonempty sequences. No term
/// depends on the number of disabled tokens or empty sequences.
struct alignas(8) SequenceReduce {
  Tape tape;
  Local local;

  size_t elements() const {
    return 1;
  }

  bool overlaps(Region region) const {
    return tape.overlaps(region) || local.overlaps(region);
  }

  Status check() const {
    return local.check(tape);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    return records(elements(), workers, worker, metrics, [&](size_t) {
      Objective result{tape.spec().epoch, local.count};
      Status status = reduce(result);
      if (status == Status::ok) {
        status = result.check(tape.spec(), local.count);
      }
      if (status == Status::ok) {
        local.objective.as<Objective>()[0] = result;
      }
      return status;
    });
  }

private:
  Status reduce(Objective& result) const {
    auto summaries = local.summaries.as<const SequenceSummary>();
    dnn::Total weights;
    dnn::Total balance;
    dnn::Total z;
    dnn::Total entropy;
    uint32_t next = 0;
    uint32_t active = 0;
    for (size_t i = 0; i < local.count; ++i) {
      const auto& item = summaries[i];
      Status status = item.check(tape.spec(), i);
      if (status != Status::ok) {
        return status;
      }
      if (item.first != next) {
        return Status::wrong_order;
      }
      next = item.end;
      active += item.active;
      if (item.weight) {
        ++result.contributing;
        weights.add(item.weight);
        balance.add(item.weight * item.balance);
        z.add(item.weight * item.z_loss);
        entropy.add(item.weight * item.entropy);
      }
    }
    const auto& summary = tape.map.summary.as<const Summary>()[0];
    Status status = summary.check(tape.spec());
    if (status != Status::ok) {
      return status;
    }
    if (next != tape.spec().tokens || active != summary.active) {
      return Status::incomplete;
    }
    result.weight = weights.value();
    if (result.weight) {
      result.balance = balance.value() / result.weight;
      result.z_loss = z.value() / result.weight;
      result.entropy = entropy.value() / result.weight;
    }
    return Status::ok;
  }
};

using MeasureLaunch = tensor::Launch<Measure>;
using SequenceReduceLaunch = tensor::Launch<SequenceReduce>;

} // namespace aigpu::moe

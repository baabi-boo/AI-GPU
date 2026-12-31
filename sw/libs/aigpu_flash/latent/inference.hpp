// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "materialize.hpp"
#include "source.hpp"
#include "../training.hpp"

namespace aigpu::flash::latent {

enum class Phase : uint8_t {
  validate,
  absorb,
  materialize,
  attention,
  restore,
  hidden_gradient,
  attention_gradient,
  query_gradient,
  projection_gradient,
  cache_gradient,
  complete
};

struct Result {
  Status status = Status::ok;
  Phase phase = Phase::validate;
  Step attention_step = Step::validate;
  size_t launches = 0;
  Metrics metrics;

  bool success() const {
    return status == Status::ok && phase == Phase::complete;
  }

  template <typename Runner, typename Operation>
  bool submit(Runner& runner, Phase stage, const Operation& operation) {
    phase = stage;
    Metrics work;
    status = runner.run(operation, work);
    if (status != Status::ok) {
      return false;
    }
    ++launches;
    status = metrics.add(work);
    return status == Status::ok;
  }

  bool include(Phase stage, const Report& attention) {
    phase = stage;
    attention_step = attention.step;
    launches += attention.launches;
    status = attention.status;
    if (!attention.success()) {
      if (status == Status::ok) {
        status = Status::incomplete;
      }
      return false;
    }
    status = metrics.add(attention.metrics);
    return status == Status::ok;
  }

  void finish(size_t cells) {
    if (metrics.elements == cells) {
      phase = Phase::complete;
    } else {
      status = Status::incomplete;
    }
  }
};

/// Validate all destinations against persistent inputs, including those
/// consumed only by an earlier or later stage. Partial launches cannot
/// corrupt a future stage's metadata through cross-operation aliases.
template <size_t Capacity>
class Destinations {
public:
  template <typename Reads>
  Status check(const Reads& reads, const Tensor* const (&tensors)[Capacity],
               const Buffer* const* buffers, size_t count) {
    size_t elements = 0;
    for (size_t i = 0; i < Capacity; ++i) {
      const Tensor& current = *tensors[i];
      if (current.absent()) {
        continue;
      }
      Status status = current.check(Access::writable);
      if (status != Status::ok) {
        return status;
      }
      if (intersects(reads, current)) {
        return Status::overlap;
      }
      for (size_t j = 0; j < i; ++j) {
        if (current.overlaps(*tensors[j])) {
          return Status::overlap;
        }
      }
      if (!kernels::checked_add(current.elements(), elements, elements)) {
        return Status::overflow;
      }
    }
    for (size_t i = 0; i < count; ++i) {
      Region region = buffers[i]->region();
      if (reads.overlaps(region)) {
        return Status::overlap;
      }
      for (size_t j = 0; j < Capacity; ++j) {
        if (tensors[j]->overlaps(region)) {
          return Status::overlap;
        }
      }
      for (size_t j = 0; j < i; ++j) {
        if (region.overlaps(buffers[j]->region())) {
          return Status::overlap;
        }
      }
    }
    cells_ = elements;
    return Status::ok;
  }

  size_t cells() const {
    return cells_;
  }

private:
  size_t cells_ = 0;
};

template <typename Reader>
Status check_split(const flash::Forward<Reader>& direct, const Partitions* scratch) {
  if (!scratch) {
    return direct.check();
  }
  flash::PartialForward<Reader> partial;
  Combine combine;
  return decompose(direct, *scratch, partial, combine);
}

struct Inference {
  Input input;
  Intermediates memory;
  Tensor output;
  Buffer state;

  struct Steps {
    Project absorb;
    Attention attention;
    Project restore;
    size_t cells = 0;
  };

  Status prepare(const Partitions* split, Steps& output_steps) const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    Contract spec = input.contract();
    status = memory.check(spec);
    if (status != Status::ok) {
      return status;
    }
    Steps steps;
    Buffer limits = input.rules.batch.limits;
    steps.absorb = {spec, limits, input.projection, input.queries, memory.absorbed, Map::absorb};
    steps.restore = {spec, limits, input.projection, memory.hidden, output, Map::restore};
    status = steps.absorb.check();
    if (status != Status::ok) {
      return status;
    }
    status = steps.restore.check();
    if (status != Status::ok) {
      return status;
    }
    Rules rules;
    status = spec.absorb(input.rules, rules);
    if (status != Status::ok) {
      return status;
    }
    steps.attention = {{rules, memory.absorbed, input.cache}, memory.hidden, state};
    status = check_split(steps.attention, split);
    if (status != Status::ok) {
      return status;
    }
    const Tensor* results[] = {&memory.absorbed, &memory.hidden, &output};
    const Buffer* extra[] = {&state, split ? &split->records : nullptr,
                             split ? &split->numerators : nullptr};
    Destinations<3> destinations;
    status = destinations.check(input, results, extra, split ? 3 : 1);
    if (status != Status::ok) {
      return status;
    }
    steps.cells = destinations.cells();
    output_steps = steps;
    return Status::ok;
  }

  template <typename Runner>
  Result run(Runner& runner, const Partitions* split = nullptr) const {
    Result result;
    Steps steps;
    result.status = prepare(split, steps);
    if (result.status != Status::ok || !result.submit(runner, Phase::absorb, steps.absorb)) {
      return result;
    }
    Report attention = forward(runner, steps.attention, split);
    if (!result.include(Phase::attention, attention)
        || !result.submit(runner, Phase::restore, steps.restore)) {
      return result;
    }
    result.finish(steps.cells);
    return result;
  }
};

/// Compute the expanded form explicitly. This can be preferable for
/// a long prefill where materializing each projected key once costs
/// less than increasing the inner attention width to the latent rank.
struct Expanded {
  Input input;
  paged::Pair kv;
  Tensor output;
  Buffer state;

  struct Steps {
    Materialize project;
    flash::Attention attention;
    size_t cells = 0;
  };

  Status prepare(const Partitions* split, Steps& output_steps) const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    Steps steps;
    steps.project = {input.contract(), input.rules.batch.limits, input.cache, input.projection, kv};
    status = steps.project.check();
    if (status != Status::ok) {
      return status;
    }
    steps.attention = {{input.rules, input.queries, kv.keys, kv.values}, output, state};
    status = check_split(steps.attention, split);
    if (status != Status::ok) {
      return status;
    }
    const Tensor* results[] = {&kv.keys, &kv.values, &output};
    const Buffer* extra[] = {&state, split ? &split->records : nullptr,
                             split ? &split->numerators : nullptr};
    Destinations<3> destinations;
    status = destinations.check(input, results, extra, split ? 3 : 1);
    if (status != Status::ok) {
      return status;
    }
    steps.cells = destinations.cells();
    output_steps = steps;
    return Status::ok;
  }

  template <typename Runner>
  Result run(Runner& runner, const Partitions* split = nullptr) const {
    Result result;
    Steps steps;
    result.status = prepare(split, steps);
    if (result.status != Status::ok || !result.submit(runner, Phase::materialize, steps.project)) {
      return result;
    }
    Report attention = forward(runner, steps.attention, split);
    if (result.include(Phase::attention, attention)) {
      result.finish(steps.cells);
    }
    return result;
  }
};

} // namespace aigpu::flash::latent

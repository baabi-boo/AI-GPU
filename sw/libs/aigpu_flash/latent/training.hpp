// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "inference.hpp"
#include "gradients.hpp"

namespace aigpu::flash::latent {

/// Keep both occurrences of each normalized latent available to the
/// dense pullback. The cache can be paged and aliased. The tape is
/// logical, with exactly one compact KV head per sequence.
struct Tape {
  Intermediates memory;
  paged::Pair logical;
  TrainingStorage attention;

  Status check(const Contract& spec) const {
    Status status = memory.check(spec);
    if (status != Status::ok) {
      return status;
    }
    auto compact = spec.compact();
    status = logical.check(spec.tokens(), compact.width, compact.values, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    status = records<Record>(attention.state, compact.query_rows());
    if (status != Status::ok) {
      return status;
    }
    status = records<Correction>(attention.corrections, compact.query_rows());
    if (status != Status::ok) {
      return status;
    }
    return records<Contribution>(attention.contributions, compact.heads, true);
  }

  bool saved(Region region) const {
    return memory.overlaps(region) || logical.overlaps(region)
        || attention.state.region().overlaps(region);
  }

  Dense dense(const Rules& compact) const {
    return {compact, memory.absorbed, logical.keys, logical.values};
  }
};

struct RecordSteps {
  Project absorb;
  Materialize materialize;
  flash::Attention attention;
  Project restore;
  size_t cells = 0;

  static Status prepare(const Input& input, Tensor output, const Tape& tape,
                        const Partitions* split, RecordSteps& steps) {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    Contract spec = input.contract();
    status = tape.check(spec);
    if (status != Status::ok) {
      return status;
    }
    Rules compact;
    status = spec.absorb(input.rules, compact);
    if (status != Status::ok) {
      return status;
    }
    RecordSteps next;
    Buffer limits = input.rules.batch.limits;
    const auto& memory = tape.memory;
    next.absorb = {spec, limits, input.projection, input.queries, memory.absorbed, Map::absorb};
    next.materialize = {spec, limits, input.cache, {}, tape.logical};
    next.attention = {tape.dense(compact), memory.hidden, tape.attention.state};
    next.restore = {spec, limits, input.projection, memory.hidden, output, Map::restore};
    status = next.absorb.check();
    if (status != Status::ok) {
      return status;
    }
    status = next.materialize.check();
    if (status != Status::ok) {
      return status;
    }
    status = check_split(next.attention, split);
    if (status != Status::ok) {
      return status;
    }
    status = next.restore.check();
    if (status != Status::ok) {
      return status;
    }
    const Tensor* tensors[] = {
      &memory.absorbed, &memory.hidden, &tape.logical.keys, &tape.logical.values, &output
    };
    const Buffer* buffers[] = {
      &tape.attention.state, &tape.attention.corrections, &tape.attention.contributions,
      split ? &split->records : nullptr, split ? &split->numerators : nullptr
    };
    Destinations<5> writes;
    status = writes.check(input, tensors, buffers, split ? 5 : 3);
    if (status != Status::ok) {
      return status;
    }
    next.cells = writes.cells();
    steps = next;
    return Status::ok;
  }

  template <typename Runner>
  Result run(Runner& runner, const Partitions* split) const {
    Result result;
    if (!result.submit(runner, Phase::absorb, absorb)
        || !result.submit(runner, Phase::materialize, materialize)) {
      return result;
    }
    Report forward_pass = forward(runner, attention, split);
    if (!result.include(Phase::attention, forward_pass)
        || !result.submit(runner, Phase::restore, restore)) {
      return result;
    }
    result.finish(cells);
    return result;
  }
};

struct Upstream {
  Tensor output;
  Tensor log_partition;
  Tensor entropy;

  bool overlaps(Region region) const {
    return output.overlaps(region) || log_partition.overlaps(region) || entropy.overlaps(region);
  }
};

/// Output derivatives are independently optional, except for latent
/// and position gradients which are requested together in the cache's
/// physical order. The cache derivative includes shared page reductions.
struct Gradients {
  Tensor queries;
  Tensor projection;
  paged::Pair cache;
  Tensor bias;
  Tensor heads;
  Tensor shared;

  bool absorb() const {
    return !queries.absent() || !projection.absent();
  }

  bool parameters() const {
    return !heads.absent() || !shared.absent();
  }

  bool empty() const {
    return !absorb() && cache.absent() && bias.absent() && !parameters();
  }
};

struct Scratch {
  Intermediates memory;
  paged::Pair logical;

  /// Disable unnecessary reverse paths, without requiring callers to
  /// reallocate a workspace that supports all gradients.
  Scratch select(const Gradients& requested) const {
    Scratch chosen = *this;
    if (!requested.absorb()) {
      chosen.memory.absorbed = {};
    }
    if (requested.cache.absent()) {
      chosen.logical = {};
    }
    return chosen;
  }

  flash::Leaves leaves(const Gradients& output) const {
    return {memory.absorbed, logical.keys, logical.values, output.bias, output.heads, output.shared};
  }
};

struct PullbackInputs {
  const Input& source;
  const Tape& tape;
  const Upstream& upstream;
  ReverseIndex reverse;

  bool overlaps(Region region) const {
    return source.overlaps(region) || tape.saved(region)
        || upstream.overlaps(region) || reverse.overlaps(region);
  }
};

struct PullbackSteps {
  Project hidden;
  flash::Backward attention;
  Project query;
  WeightGradient weights;
  CacheGradient cache;
  size_t cells = 0;

  static Status prepare(const PullbackInputs& input, Scratch work, const Gradients& output,
                        uint64_t pass, PullbackSteps& steps) {
    if (!pass || output.empty()) {
      return Status::invalid_argument;
    }
    if (output.cache.absent() && !input.reverse.absent()) {
      return Status::invalid_argument;
    }
    const auto& source = input.source;
    Contract spec = source.contract();
    Rules compact;
    Status status = spec.absorb(source.rules, compact);
    if (status != Status::ok) {
      return status;
    }
    Buffer limits = source.rules.batch.limits;
    const auto& tape = input.tape;
    const auto& dy = input.upstream;
    auto scratch = work.select(output);
    PullbackSteps next;
    next.hidden = {spec, limits, source.projection, dy.output, scratch.memory.hidden,
                   Map::restore_adjoint};
    status = next.hidden.check();
    if (status != Status::ok) {
      return status;
    }
    Reverse reverse{tape.dense(compact), scratch.memory.hidden, tape.attention.state,
                    dy.log_partition, dy.entropy, pass};
    next.attention = {{reverse, tape.attention.corrections}, scratch.leaves(output),
                      output.parameters() ? tape.attention.contributions : Buffer{}};
    size_t cells;
    status = next.attention.check(cells);
    if (status != Status::ok) {
      return status;
    }
    if (!output.queries.absent()) {
      next.query = {spec, limits, source.projection, scratch.memory.absorbed,
                    output.queries, Map::absorb_adjoint};
      status = next.query.check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (!output.projection.absent()) {
      next.weights = {spec, limits, source.queries, tape.memory.hidden,
                      scratch.memory.absorbed, dy.output, output.projection};
      status = next.weights.check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (!output.cache.absent()) {
      next.cache = {spec, limits, source.cache.table, input.reverse, scratch.logical, output.cache};
      status = next.cache.check();
      if (status != Status::ok) {
        return status;
      }
    }
    const Tensor* results[] = {
      &scratch.memory.absorbed, &scratch.memory.hidden, &scratch.logical.keys, &scratch.logical.values,
      &output.queries, &output.projection, &output.cache.keys, &output.cache.values,
      &output.bias, &output.heads, &output.shared
    };
    const Buffer* buffers[] = {&tape.attention.corrections, &tape.attention.contributions};
    Destinations<11> writes;
    status = writes.check(input, results, buffers, 2);
    if (status != Status::ok) {
      return status;
    }
    next.cells = writes.cells();
    steps = next;
    return Status::ok;
  }

  template <typename Runner>
  Result run(Runner& runner) const {
    Result result;
    if (!result.submit(runner, Phase::hidden_gradient, hidden)) {
      return result;
    }
    Report backward = attention.run(runner);
    if (!result.include(Phase::attention_gradient, backward)) {
      return result;
    }
    if (!query.output.absent() && !result.submit(runner, Phase::query_gradient, query)) {
      return result;
    }
    if (!weights.output.absent() && !result.submit(runner, Phase::projection_gradient, weights)) {
      return result;
    }
    if (!cache.output.absent() && !result.submit(runner, Phase::cache_gradient, cache)) {
      return result;
    }
    result.finish(cells);
    return result;
  }
};

/// A training record borrows the input and tape. Repeated backward
/// calls can request different subsets while the record stays immutable.
class Training {
public:
  bool ready() const {
    return valid_;
  }

  uint64_t generation() const {
    return valid_ ? input_.rules.generation : 0;
  }

  void reset() {
    valid_ = false;
    input_ = {};
    tape_ = {};
    pass_ = 0;
  }

  template <typename Runner>
  Result record(Runner& runner, const Input& input, Tensor output, const Tape& tape,
                const Partitions* split = nullptr) {
    reset();
    RecordSteps steps;
    Result result;
    result.status = RecordSteps::prepare(input, output, tape, split, steps);
    if (result.status != Status::ok) {
      return result;
    }
    result = steps.run(runner, split);
    if (result.success()) {
      input_ = input;
      tape_ = tape;
      valid_ = true;
    }
    return result;
  }

  template <typename Runner>
  Result backward(Runner& runner, const Upstream& upstream, const Gradients& output,
                  Scratch scratch, ReverseIndex reverse = {}) {
    Result result;
    if (!valid_) {
      result.status = Status::incomplete;
      return result;
    }
    if (pass_ == UINT64_MAX) {
      result.status = Status::overflow;
      return result;
    }
    PullbackSteps steps;
    PullbackInputs inputs{input_, tape_, upstream, reverse};
    result.status = PullbackSteps::prepare(inputs, scratch, output, ++pass_, steps);
    if (result.status != Status::ok) {
      return result;
    }
    return steps.run(runner);
  }

private:
  bool valid_ = false;
  uint64_t pass_ = 0;
  Input input_;
  Tape tape_;
};

} // namespace aigpu::flash::latent

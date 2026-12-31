// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "inference.hpp"
#include "folded_map.hpp"

namespace aigpu::flash::latent {

struct FoldedInput {
  Basis basis;
  Rules rules;
  Tensor queries;
  Folded parameters;
  Cache cache;

  Status check() const {
    Status status = parameters.check(basis);
    if (status != Status::ok) {
      return status;
    }
    Rules compact;
    status = basis.spec.absorb(rules, compact);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(queries, basis.tokens(), basis.query_width);
    if (status != Status::ok) {
      return status;
    }
    return cache.check(basis.spec.storage());
  }

  bool overlaps(Region region) const {
    return rules.overlaps(region) || queries.overlaps(region)
        || parameters.overlaps(region) || cache.overlaps(region);
  }
};

/// Decode from the normalized query adapter and restore a model-width
/// output directly. The usual per-head query and value projections are
/// absent from the working set. Folded parameters are reusable between
/// calls until the underlying model weights change.
struct FoldedInference {
  FoldedInput input;
  Intermediates memory;
  Tensor output;
  Buffer state;

  struct Steps {
    FoldedMap absorb;
    Attention attention;
    FoldedMap restore;
    size_t cells = 0;
  };

  Status prepare(const Partitions* split, Steps& output_steps) const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = memory.check(input.basis.spec);
    if (status != Status::ok) {
      return status;
    }
    Buffer limits = input.rules.batch.limits;
    Steps next;
    next.absorb = {input.basis, limits, input.parameters.query,
                   input.queries, memory.absorbed, Map::absorb};
    next.restore = {input.basis, limits, input.parameters.output,
                    memory.hidden, output, Map::restore};
    status = next.absorb.check();
    if (status != Status::ok) {
      return status;
    }
    status = next.restore.check();
    if (status != Status::ok) {
      return status;
    }
    Rules compact;
    status = input.basis.spec.absorb(input.rules, compact);
    if (status != Status::ok) {
      return status;
    }
    next.attention = {{compact, memory.absorbed, input.cache}, memory.hidden, state};
    status = check_split(next.attention, split);
    if (status != Status::ok) {
      return status;
    }
    const Tensor* tensors[] = {&memory.absorbed, &memory.hidden, &output};
    const Buffer* buffers[] = {&state, split ? &split->records : nullptr,
                               split ? &split->numerators : nullptr};
    Destinations<3> destinations;
    status = destinations.check(input, tensors, buffers, split ? 3 : 1);
    if (status != Status::ok) {
      return status;
    }
    next.cells = destinations.cells();
    output_steps = next;
    return Status::ok;
  }

  template <typename Runner>
  Result run(Runner& runner, const Partitions* split = nullptr) const {
    Steps steps;
    Result result;
    result.status = prepare(split, steps);
    if (result.status != Status::ok || !result.submit(runner, Phase::absorb, steps.absorb)) {
      return result;
    }
    auto report = forward(runner, steps.attention, split);
    if (result.include(Phase::attention, report)
        && result.submit(runner, Phase::restore, steps.restore)) {
      result.finish(steps.cells);
    }
    return result;
  }
};

/// Compare the projection work of folded and unfused absorbed decode.
/// Scores count multiply-add terms per active token, plus one-time
/// parameter conversion, independent of parallelism and cache locality.
struct FoldCost {
  long double setup = 0;
  long double separate = 0;
  long double folded = 0;
  size_t query_bytes = 0;
  size_t output_bytes = 0;

  static Status describe(Basis basis, quant::Specification query, quant::Specification output,
                         FoldCost& result) {
    Status status = basis.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& spec = basis.spec;
    const auto& grid = spec.grid;
    FoldCost next;
    long double heads = grid.heads;
    next.setup = heads * spec.rank
               * (static_cast<long double>(spec.content()) * basis.query_width
                 + static_cast<long double>(grid.values) * basis.output_width);
    next.separate = heads * grid.width * basis.query_width
                  + heads * spec.rank * spec.group_rows()
                  + heads * grid.values * basis.output_width;
    next.folded = heads * spec.compact().width * basis.query_width
                + heads * spec.rank * basis.output_width;
    status = estimate(basis.query_rows(true), basis.query_width, query, next.query_bytes);
    if (status != Status::ok) {
      return status;
    }
    status = estimate(basis.output_width, basis.value_columns(true), output, next.output_bytes);
    if (status != Status::ok) {
      return status;
    }
    if (next.query_bytes > PTRDIFF_MAX - next.output_bytes) {
      return Status::overflow;
    }
    result = next;
    return Status::ok;
  }

  size_t bytes() const {
    return query_bytes + output_bytes;
  }

  bool saves_work(size_t tokens, size_t budget) const {
    return bytes() <= budget && separate > folded && tokens * (separate - folded) > setup;
  }

private:
  static Status estimate(size_t rows, size_t cols, quant::Specification encoding, size_t& bytes) {
    quant::Capacity size;
    Status status = quant::storage_for({rows, cols, Layout::row_major, encoding}, size);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::checked_add(size.data_bytes, size.scale_bytes, bytes) || bytes > PTRDIFF_MAX) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

} // namespace aigpu::flash::latent

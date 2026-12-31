// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reference.hpp"

namespace reference {

inline q::Shape matrix(size_t rows, size_t cols, Layout layout = Layout::row_major,
                       q::Specification spec = {}) {
  return {rows, cols, layout, spec};
}

struct Data : Model {
  Pitched queries;
  Pitched keys;
  Pitched value;
  Pitched offsets;
  Pitched output;
  Pitched upstream;
  Pitched partition;
  Pitched entropy;
  std::vector<Record> state;
  std::vector<Correction> corrections;
  std::vector<Contribution> contributions;
  std::vector<uint8_t> visible;
  std::vector<uint8_t> keep;
  std::vector<Record> local;
  std::vector<double> numerators;
  std::vector<uint32_t> starts;
  std::vector<uint32_t> blocks;
  std::vector<aigpu::dnn::Segment> segments;
  uint64_t generation = 17;

  Data(Geometry grid, BiasScope kind = BiasScope::entry, q::Specification x = {},
       q::Specification k = {}, q::Specification v = {}, q::Specification y = {})
      : Model(grid)
      , queries(matrix(q_rows, grid.width, Layout::column_major, x))
      , keys(matrix(k_rows, grid.width, Layout::row_major, k))
      , value(matrix(k_rows, grid.values, Layout::column_major, v))
      , offsets(matrix(kind == BiasScope::shared ? 1
                    : kind == BiasScope::head ? grid.heads : q_rows, grid.keys))
      , output(matrix(q_rows, grid.values, Layout::row_major, y))
      , upstream(matrix(q_rows, grid.values, Layout::column_major))
      , partition(matrix(q_rows, 1))
      , entropy(matrix(q_rows, 1, Layout::column_major))
      , state(q_rows)
      , corrections(q_rows)
      , contributions(grid.heads) {
    scope = kind;
    bias.resize(bias_rows() * shape.keys);
  }

  TrainingStorage tape() {
    return {location(state), location(corrections), location(contributions)};
  }

  Partitions split(uint32_t count) {
    local.resize(q_rows * count);
    numerators.resize(q_rows * count * shape.values);
    return {location(local), location(numerators), count};
  }

  Attention prepare(bool use_bitmap = true) {
    q_data = queries.fill(q_data);
    k_data = keys.fill(k_data);
    v_data = value.fill(v_data);
    dy = upstream.fill(dy);
    dz = partition.fill(dz);
    dh = entropy.fill(dh);
    Tensor bias_tensor;
    if (!bias.empty()) {
      bias = offsets.fill(bias);
      bias_tensor = offsets.tensor();
    }
    Rules rules{};
    rules.generation = generation;
    rules.batch = {shape, location(bounds)};
    rules.scoring = {bias_tensor, location(slopes), location(temperatures), scale, cap, scope};
    if (rotated) {
      rules.rotary = {location(rotations), 0, uint32_t(rotations.size() * 2 / rotated),
                      start, rotated, pairing};
    }
    if (use_bitmap) {
      visible = bitmap(eligible, shape.keys);
      rules.mask.columns = {{}, location(visible), visible.size() / q_rows};
    }
    keep = bitmap(kept, shape.keys);
    rules.dropout = {{{}, location(keep), keep.size() / q_rows}, dropout};
    return {{rules, queries.tensor(), keys.tensor(), value.tensor()}, output.output(), location(state)};
  }

  /// The row bitmap deliberately has a different pattern from the CSR,
  /// segment bounds, dropout and causal-local filter.
  void combined(Rules& rules) {
    segments.assign(q_rows, {0, shape.keys - 1});
    for (size_t i = 1; i < q_rows; i += 2) {
      segments[i] = {1, shape.keys - 1};
    }
    rules.mask.columns.segments = location(segments);
    rules.mask.window = Window::causal(3, 1);
    starts = {0};
    blocks.clear();
    size_t chunks = (shape.queries + 1) / 2;
    for (size_t i = 0; i < chunks * shape.heads; ++i) {
      for (size_t k = 0; k < shape.keys; k += 2) {
        if ((i + k / 2) % 4 != 1) {
          blocks.push_back(k / 2);
        }
      }
      starts.push_back(blocks.size());
    }
    rules.mask.blocks = {location(starts), location(blocks), 2, 2, uint32_t(blocks.size()),
                         BlockScope::head};
    for (size_t b = 0; b < shape.batches; ++b) {
      for (size_t t = 0; t < shape.queries; ++t) {
        size_t qpos = bounds[b].query_origin + t;
        for (size_t h = 0; h < shape.heads; ++h) {
          size_t row = offset(b, t, h, shape.queries, shape.heads);
          auto seg = segments[row];
          for (size_t k = 0; k < shape.keys; ++k) {
            size_t kpos = bounds[b].key_origin + k;
            bool causal = kpos <= qpos && (k == 0 || qpos - kpos <= 3);
            bool sparse = (h * chunks + t / 2 + k / 2) % 4 != 1;
            bool selected = k >= seg.first && k < seg.first + seg.count;
            eligible[row * shape.keys + k] &= causal && sparse && selected;
          }
        }
      }
    }
  }
};

} // namespace reference

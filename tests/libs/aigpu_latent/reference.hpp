// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_flash/latent/plan.hpp"
#include "aigpu_flash/latent/reverse_plan.hpp"
#include "aigpu_flash/reference.hpp"

namespace latent_test {

using namespace reference;
namespace l = aigpu::flash::latent;
namespace p = aigpu::flash::paged;
constexpr Layout rows = Layout::row_major;

/// Expand each latent separately for every projection group. No
/// absorbed requests, shared dot products or online denominators are
/// used by the oracle.
struct Example {
  l::Contract spec;
  Model reference;
  std::vector<float> latent;
  std::vector<float> positions;
  std::vector<float> weights;
  std::vector<size_t> physical;
  std::vector<uint32_t> offsets;
  std::vector<p::Lease> leases;
  std::vector<p::Entry> entries;
  uint32_t page_size = 0;
  uint32_t stride = 0;

  explicit Example(l::Contract spec)
      : spec(spec)
      , reference(spec.grid)
      , latent(values(spec.tokens() * spec.rank, 123, .03125f))
      , positions(values(spec.tokens() * spec.rotary, 124))
      , weights(values(spec.projection_rows() * spec.rank, 126, .03125f))
      , physical(spec.tokens()) {
    REQUIRE(spec.check() == Status::ok);
    std::iota(physical.begin(), physical.end(), 0);
    reference.dz = values(reference.q_rows, 21, .03125f);
    reference.dh = values(reference.q_rows, 22, .03125f);
  }

  size_t rows_stored() const {
    return latent.size() / spec.rank;
  }

  void pages(uint32_t count, uint32_t size, std::vector<uint32_t> first,
             const std::vector<std::vector<uint32_t>>& ids) {
    REQUIRE(ids.size() == spec.grid.batches && first.size() == ids.size());
    page_size = size;
    offsets = std::move(first);
    stride = 1;
    for (const auto& row : ids) {
      stride = std::max(stride, static_cast<uint32_t>(row.size()));
    }
    leases.resize(count);
    entries.resize(ids.size() * stride);
    for (size_t batch = 0; batch < ids.size(); ++batch) {
      for (size_t i = 0; i < ids[batch].size(); ++i) {
        uint32_t page = ids[batch][i];
        REQUIRE(page < count);
        auto& lease = leases[page];
        lease.generation = page + 1;
        ++lease.owners;
        entries[batch * stride + i] = {lease.generation, page};
      }
      for (size_t j = 0; j < reference.bounds[batch].keys; ++j) {
        size_t index = j + offsets[batch];
        uint32_t page = ids[batch].at(index / size);
        physical[batch * spec.grid.keys + j] = page * size + index % size;
      }
    }
    latent = values(count * size * spec.rank, 127, .03125f);
    positions = values(count * size * spec.rotary, 128);
  }

  p::Table table() {
    if (!page_size) {
      return {};
    }
    auto count = static_cast<uint32_t>(leases.size());
    p::Pool pool{count, page_size, 1};
    return {pool, location(entries), location(leases), location(offsets), count + 1, stride};
  }

  void configure_mask() {
    for (size_t b = 0; b < spec.grid.batches; ++b) {
      for (size_t i = 0; i < spec.grid.queries; ++i) {
        for (size_t h = 0; h < spec.grid.heads; ++h) {
          size_t row = reference.offset(b, i, h, spec.grid.queries, spec.grid.heads);
          const auto& seq = reference.bounds[b];
          for (size_t j = 0; j < spec.grid.keys; ++j) {
            size_t index = row * spec.grid.keys + j;
            reference.eligible[index] = (j + seq.key_origin <= i + seq.query_origin);
            reference.kept[index] = (index + i + 1) % 5 != 0;
          }
        }
      }
    }
    reference.dropout = 1.25f;
  }

  void expand() {
    auto& ref = reference;
    const auto& grid = spec.grid;
    const auto width = spec.content();
    std::fill(ref.k_data.begin(), ref.k_data.end(), 0);
    std::fill(ref.v_data.begin(), ref.v_data.end(), 0);
    for (size_t batch = 0; batch < grid.batches; ++batch) {
      for (size_t j = 0; j < ref.bounds[batch].keys; ++j) {
        size_t slot = physical.at(batch * grid.keys + j);
        for (size_t group = 0; group < grid.kv_heads; ++group) {
          size_t row = ref.offset(batch, j, group, grid.keys, grid.kv_heads);
          for (size_t c = 0; c < width + grid.values; ++c) {
            double sum = 0;
            for (size_t r = 0; r < spec.rank; ++r) {
              size_t index = (group * (width + grid.values) + c) * spec.rank + r;
              sum += double(latent.at(slot * spec.rank + r)) * weights.at(index);
            }
            if (c < width) {
              ref.k_data.at(row * grid.width + c) = sum;
            } else {
              ref.v_data.at(row * grid.values + c - width) = sum;
            }
          }
          for (size_t i = 0; i < spec.rotary; ++i) {
            ref.k_data.at(row * grid.width + width + i) = positions.at(slot * spec.rotary + i);
          }
        }
      }
    }
  }

  reference::Result compute() {
    expand();
    return reference.compute();
  }

  std::vector<float> derivatives(std::vector<float>& target) {
    std::vector<float> result;
    constexpr float step = 0x1p-10f;
    for (float& parameter : target) {
      float old = parameter;
      parameter = old + step;
      double high = compute().loss;
      parameter = old - step;
      double low = compute().loss;
      parameter = old;
      result.push_back((high - low) / (2 * step));
    }
    return result;
  }
};

struct Features {
  Example& example;
  Pitched queries;
  Pitched latent;
  Pitched positions;
  Pitched projection;
  Pitched bias;
  Pitched output;
  std::vector<uint8_t> keep;

  explicit Features(Example& data, q::Specification code = {}, q::Specification weight = {})
      : example(data)
      , queries({data.reference.q_rows, data.spec.grid.width, Layout::column_major, {}})
      , latent({data.rows_stored(), data.spec.rank, rows, code})
      , positions({data.rows_stored(), data.spec.rotary, rows, {}})
      , projection({data.spec.projection_rows(), data.spec.rank, Layout::column_major, weight})
      , bias({data.reference.q_rows, data.spec.grid.keys, rows, {}})
      , output({data.reference.q_rows, data.spec.grid.values, rows, {}})
      , keep(bitmap(data.reference.kept, data.spec.grid.keys)) {
    queries.fill(data.reference.q_data);
    data.latent = latent.fill(data.latent);
    positions.fill(data.positions);
    data.weights = projection.fill(data.weights);
    bias.fill(data.reference.bias);
  }

  l::Input input() {
    auto& model = example.reference;
    Batch batch{example.spec.grid, location(model.bounds)};
    Dropout dropout{{{}, location(keep), (example.spec.grid.keys + 7) / 8}, model.dropout};
    Scoring scoring{bias.tensor(), location(model.slopes), location(model.temperatures),
                    model.scale, model.cap};
    Rotary rotary;
    if (!model.rotations.empty()) {
      uint32_t count = model.rotations.size() * 2 / model.rotated;
      rotary = {location(model.rotations), 0, count, model.start, model.rotated, model.pairing};
    }
    Rules rules{batch, {Window::causal(), {}, {}}, dropout, scoring, rotary, 73};
    return {rules, queries.tensor(), projection.tensor(),
            {latent.tensor(), positions.tensor(), example.table()}};
  }
};

inline Example small(bool pages) {
  Example example({{2, 2, 3, 4, 2, 4, 2, Order::head_major}, 3, 2});
  example.reference.bounds = {{2, 3, 3, 2}, {1, 2, 3, 2}};
  if (pages) {
    example.pages(4, 2, {1, 0}, {{3, 1}, {1}});
  }
  example.reference.angles(2, 2, 6, Pairing::split_half);
  example.configure_mask();
  return example;
}

} // namespace latent_test

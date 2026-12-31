// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/plan.hpp"
#include "check.hpp"

#include <algorithm>
#include <limits>
#include <vector>

using namespace aigpu::blas::wmma;
using namespace aigpu::kernels;

namespace {

void cover(size_t tiles, size_t steps, Algorithm algorithm, uint32_t parts) {
  Geometry geometry;
  geometry.rows_per_grid = 1;
  geometry.steps = steps;
  geometry.tiles = tiles;
  Work work;
  REQUIRE(Work::plan(geometry, {1, parts, algorithm}, work) == Status::ok);
  Counts count = work.counts();
  REQUIRE(count.tasks == (algorithm == Algorithm::stream_k ? parts : tiles * parts));
  std::vector<size_t> slots(count.partials, SIZE_MAX);
  std::vector<size_t> starts(tiles, SIZE_MAX);
  std::vector<size_t> lengths(tiles);
  std::vector<bool> merged(tiles);
  size_t expected = 0;
  size_t longest = 0;
  size_t shortest = SIZE_MAX;
  for (size_t task = 0; task < count.tasks; ++task) {
    Cursor cursor;
    REQUIRE(work.start(task, cursor) == Status::ok);
    REQUIRE(cursor.position == expected && cursor.limit > expected);
    longest = std::max(longest, cursor.limit - cursor.position);
    shortest = std::min(shortest, cursor.limit - cursor.position);
    while (!cursor.done()) {
      Segment segment = work.next(cursor);
      REQUIRE(segment.tile == expected / steps && segment.first_k == expected % steps);
      REQUIRE(segment.last_k > segment.first_k && segment.last_k <= steps);
      expected += segment.last_k - segment.first_k;
      REQUIRE(cursor.position == expected && cursor.position <= cursor.limit);
      if (segment.partial()) {
        REQUIRE(segment.slot < slots.size() && slots[segment.slot] == SIZE_MAX);
        slots[segment.slot] = task;
        starts[segment.tile] = std::min(starts[segment.tile], task);
        ++lengths[segment.tile];
      } else {
        REQUIRE(segment.first_k == 0 && segment.last_k == steps);
      }
    }
  }
  REQUIRE(expected == tiles * steps && longest - shortest <= 1);
  for (size_t index = 0; index < count.reductions; ++index) {
    Merge merge;
    REQUIRE(work.merge(index, merge) == Status::ok);
    if (merge.active()) {
      REQUIRE(merge.tile < tiles && !merged[merge.tile]);
      merged[merge.tile] = true;
      REQUIRE(merge.first_task == starts[merge.tile]);
      REQUIRE(merge.last_task - merge.first_task == lengths[merge.tile]);
      REQUIRE(lengths[merge.tile] >= 2);
      for (size_t task = merge.first_task; task < merge.last_task; ++task) {
        size_t slot = work.source(merge, task);
        REQUIRE(slot < slots.size() && slots[slot] == task);
        slots[slot] = SIZE_MAX;
      }
    }
  }
  REQUIRE(std::all_of(slots.begin(), slots.end(), [](size_t x) { return x == SIZE_MAX; }));
  for (size_t tile = 0; tile < tiles; ++tile) {
    REQUIRE(merged[tile] == (lengths[tile] != 0));
  }
  Cursor end;
  Merge none;
  REQUIRE(work.start(count.tasks, end) == Status::invalid_argument);
  REQUIRE(work.merge(count.reductions, none) == Status::invalid_argument);
}

void partitions() {
  for (size_t tiles = 1; tiles <= 13; ++tiles) {
    for (size_t steps = 1; steps <= 19; ++steps) {
      cover(tiles, steps, Algorithm::direct, 1);
      for (size_t parts = 2; parts <= tiles * steps; ++parts) {
        cover(tiles, steps, Algorithm::stream_k, parts);
        if (parts <= steps) {
          cover(tiles, steps, Algorithm::split_k, parts);
        }
      }
    }
  }
  Geometry geometry;
  geometry.rows_per_grid = 3;
  geometry.tiles = 3;
  geometry.steps = 7;
  Work work;
  REQUIRE(Work::plan(geometry, {1, 0}, work) == Status::invalid_shape);
  REQUIRE(Work::plan(geometry, {1, 8, Algorithm::split_k}, work) == Status::invalid_shape);
  REQUIRE(Work::plan(geometry, {1, 22, Algorithm::stream_k}, work) == Status::invalid_shape);
  REQUIRE(Work::plan(geometry, {4, 2, Algorithm::stream_k}, work) == Status::invalid_shape);
  REQUIRE(Work::plan(geometry, {1, 2, Algorithm::direct}, work) == Status::invalid_argument);
  Tiling dirty;
  dirty.reserved[6] = 1;
  REQUIRE(Work::plan(geometry, dirty, work) == Status::invalid_argument);
  geometry.steps = SIZE_MAX / 3 + 1;
  REQUIRE(Work::plan(geometry, {}, work) == Status::overflow);
  Counts total{1, 2, 3};
  REQUIRE(total.advance({0, 0, UINT64_MAX}, total) == Status::overflow);
  REQUIRE(total.advance({UINT64_MAX, 0, 0}, total) == Status::overflow);
  REQUIRE(total.equals({1, 2, 3}));
  size_t bytes;
  REQUIRE(Counts{1, 1, UINT64_MAX}.workspace_bytes(bytes) == Status::overflow);
}

Group product(uint64_t address, Tiling tiling = {}) {
  Group group;
  group.problem = {11, 6, 87, Format::f16};
  group.inputs.a = {0x1000, 3072};
  group.inputs.b = {0x2000, 1536};
  group.output = {{address, 264}, {}, {}, 6, 0, {}, 1};
  group.tiling = tiling;
  return group;
}

void plan_tests() {
  Group groups[] = {product(0x3000), product(0x4000, {2, 3, Algorithm::split_k}),
                    product(0x5000), product(0x6000, {1, 5, Algorithm::stream_k}),
                    product(0x7000)};
  Plan plan;
  REQUIRE(Plan::build(view(groups).read_only(), plan) == Status::ok);
  REQUIRE(plan.counts().equals({17, 4, 12}));
  auto stats = plan.stats();
  REQUIRE(stats.output_tiles == 10 && stats.tile_steps == 60 && stats.logical_cells == 330);
  Resources size;
  REQUIRE(plan.resources(5, size) == Status::ok);
  REQUIRE(size.table_bytes == 5 * sizeof(Record));
  REQUIRE(size.scratch_bytes == 12 * partial_bytes);
  REQUIRE(size.report_bytes == 5 * 32 && size.reduce_blocks == 4);
  Launches launches;
  Buffer table{0x8000, size.table_bytes};
  Buffer scratch{0x9000, size.scratch_bytes};
  Buffer reports{0xa000, size.report_bytes};
  REQUIRE(plan.bind(5, table, scratch, reports, launches) == Status::ok);
  REQUIRE(launches.needs_reduce());
  for (auto args : {launches.multiply, launches.reduce}) {
    uint64_t end = 0;
    uint64_t base = 0;
    for (size_t i = 0; i < plan.table().size; ++i) {
      auto& record = plan.table()[i];
      size_t next = record.end.entries(args.phase);
      for (size_t item = end; item < next; ++item) {
        Assignment assignment;
        REQUIRE(args.lookup(plan.table(), item, assignment) == Status::ok);
        REQUIRE(assignment.index == item - end && assignment.base == base);
        REQUIRE(assignment.group == &record.group);
      }
      end = next;
      base = record.end.partials;
    }
    Assignment assignment;
    REQUIRE(args.lookup(plan.table(), end, assignment) == Status::invalid_argument);
    REQUIRE(args.lookup(plan.table().slice(0, 4), 0, assignment) == Status::insufficient_storage);
  }

  std::vector<Record> changed(plan.table().data, plan.table().data + plan.table().size);
  Span<const Record> damaged{changed.data(), changed.size()};
  Assignment assignment;
  changed[1].end.partials += 1;
  REQUIRE(launches.multiply.lookup(damaged, 3, assignment) == Status::malformed);
  changed.back().end.tasks += 1;
  REQUIRE(launches.reduce.lookup(damaged, 3, assignment) == Status::malformed);
  REQUIRE(plan.bind(0, table, scratch, reports, launches) == Status::invalid_shape);
  REQUIRE(plan.bind(5, table, scratch, scratch, launches) == Status::overlap);
  REQUIRE(plan.bind(5, table, scratch, {0x1000, 256}, launches) == Status::overlap);
  REQUIRE(plan.bind(5, table, {0x9000, size.scratch_bytes - 1}, reports, launches)
          == Status::insufficient_storage);
  REQUIRE(plan.bind(5, {0x8004, size.table_bytes}, scratch, reports, launches) == Status::misaligned);
  groups[4].inputs.b.address = groups[2].output.result.address + 4;
  REQUIRE(Plan::build(view(groups).read_only(), plan) == Status::overlap);
  REQUIRE(plan.counts().equals({17, 4, 12}));
  groups[4] = product(0x3104);
  REQUIRE(Plan::build(view(groups).read_only(), plan) == Status::overlap);
  REQUIRE(Plan::build({groups, 1}, plan) == Status::ok);
  REQUIRE(plan.bind(8, table, {}, reports, launches) == Status::ok);
  REQUIRE(!launches.needs_reduce() && launches.multiply.dispatch.blocks == 2);
  REQUIRE(plan.bind(8, table, scratch, reports, launches) == Status::invalid_argument);
}

void batch_tests() {
  Strided batch;
  batch.base = product(0x6000);
  batch.base.inputs.a.bytes = 3 * 3072;
  batch.base.inputs.b.address = 0x5000;
  batch.base.output.result.bytes = 3 * 300;
  batch.base.output.transform.beta = 0.5f;
  batch.base.output.residual = {0x9000, 3 * 264};
  batch.base.output.residual_leading = 6;
  batch.base.output.bias = {0x8000, 24};
  batch.count = 3;
  batch.stride.a = 3072;
  batch.stride.result = 300;
  batch.stride.residual = 264;
  Group member;
  REQUIRE(batch.member(2, member) == Status::ok);
  REQUIRE(member.inputs.a.address == 0x1000 + 2 * 3072 && member.inputs.a.bytes == 3072);
  REQUIRE(member.inputs.b.address == 0x5000 && member.output.bias.address == 0x8000);
  REQUIRE(member.output.residual.address == 0x9000 + 528);
  REQUIRE(member.output.result.address == 0x6000 + 600 && member.output.result.bytes == 264);
  REQUIRE(batch.member(3, member) == Status::invalid_argument);
  Plan plan;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::ok);
  REQUIRE(plan.table().size == 3 && plan.counts().equals({6, 0, 0}));
  batch.stride.result = 296;
  batch.stride.selectors = 4;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::invalid_argument);
  batch.stride.selectors = 0;
  batch.stride.result = 0;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::overlap);
  batch.stride.result = 265;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::misaligned);
  batch.stride.result = 320;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::insufficient_storage);
  batch.stride.result = SIZE_MAX - 3;
  REQUIRE(Plan::batches({&batch, 1}, plan) == Status::overflow);
  REQUIRE(plan.table().size == 3);
}

void cost_tests() {
  Problem long_k{1, 1, 16384, Format::f16};
  Budget budget{8, 4, 32, 16384, 1};
  Estimate best;
  REQUIRE(choose(long_k, budget, best) == Status::ok);
  REQUIRE(best.tiling.algorithm != Algorithm::direct && best.cost < 1024);
  REQUIRE(best.scratch_bytes <= budget.scratch_bytes && best.tiling.group_height == 1);
  Estimate direct;
  REQUIRE(estimate(long_k, {}, budget, direct) == Status::ok);
  REQUIRE(direct.cost == 1024 && direct.scratch_bytes == 0);
  budget.scratch_bytes = 0;
  REQUIRE(choose(long_k, budget, best) == Status::ok);
  REQUIRE(best.tiling.algorithm == Algorithm::direct && best.scratch_bytes == 0);
  REQUIRE(estimate(long_k, {1, 2, Algorithm::split_k}, budget, best) == Status::insufficient_storage);
  budget.warps = 0;
  REQUIRE(choose(long_k, budget, best) == Status::invalid_argument);
  budget = {8, 2, 8, 4096, 1};
  Problem ragged{9, 17, 1024, Format::f16};
  REQUIRE(choose(ragged, budget, best) == Status::ok);
  REQUIRE(best.tiling.algorithm == Algorithm::stream_k && best.cost < 64);
  REQUIRE(best.tiling.group_height == 2 && best.scratch_bytes <= 4096);
  REQUIRE(estimate(ragged, best.tiling, budget, direct) == Status::ok);
  REQUIRE(direct.cost == best.cost);

  Budget maximum{UINT32_MAX, 1, UINT32_MAX, 0, 1};
  REQUIRE(choose({1, 1, 1, Format::f16}, maximum, best) == Status::ok);
  REQUIRE(best.tiling.algorithm == Algorithm::direct && best.cost == 1);
}

void reductions() {
  uint32_t words[partial_cells * 2]{};
  Partials partials{view(words)};
  Span<uint32_t> one;
  REQUIRE(partials.tile(2, one) == Status::insufficient_storage);
  REQUIRE(partials.tile(1, one) == Status::ok && one.size == partial_cells);
  Assignment task;
  Group group;
  int32_t integer = 0;
  group.problem = {1, 1, 64, Format::i8};
  group.output.result = {reinterpret_cast<uintptr_t>(&integer), 4};
  group.output.leading = 1;
  Geometry geometry;
  REQUIRE(Geometry::compute(group.problem, geometry) == Status::ok);
  REQUIRE(Work::plan(geometry, {1, 2, Algorithm::split_k}, task.work) == Status::ok);
  task.group = &group;
  Merge merge;
  REQUIRE(task.work.merge(0, merge) == Status::ok);
  words[0] = UINT32_MAX;
  one[0] = 13;
  REQUIRE(partials.reduce(task, merge, 0, 0) == Status::ok && integer == 12);
  words[0] = INT32_MAX;
  REQUIRE(partials.reduce(task, merge, 0, 0) == Status::overflow && integer == 12);
  group.problem.format = Format::e4m3fn;
  float output = -1;
  group.output.result.address = reinterpret_cast<uintptr_t>(&output);
  group.output.transform = {1, 0, 0, 0, Activation::relu};
  words[0] = aigpu::quant::bits_of(2);
  one[0] = aigpu::quant::bits_of(-9);
  REQUIRE(partials.reduce(task, merge, 0, 0) == Status::ok && output == 0);
  words[0] = aigpu::quant::bits_of(NAN);
  REQUIRE(partials.reduce(task, merge, 0, 0) == Status::nonfinite);
  words[0] = one[0] = aigpu::quant::bits_of(std::numeric_limits<float>::max());
  REQUIRE(partials.reduce(task, merge, 0, 0) == Status::overflow);
}

} // namespace

int main() {
  partitions();
  plan_tests();
  batch_tests();
  cost_tests();
  reductions();
  return check::done("WMMA schedule");
}

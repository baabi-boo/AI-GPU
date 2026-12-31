// SPDX-License-Identifier: Apache-2.0
#include "plan.hpp"

#include <algorithm>
#include <utility>

namespace aigpu::blas::wmma {
namespace {

using kernels::checked_add;
using kernels::checked_mul;
using kernels::ceil_div;

Status slice(Buffer backing, size_t bytes, size_t stride, size_t index, Buffer& output) {
  Status status = backing.check(bytes, alignof(uint32_t));
  if (status != Status::ok) {
    return status;
  }
  if (bytes == 0) {
    if (stride != 0) {
      return Status::invalid_argument;
    }
    output = {};
    return Status::ok;
  }
  if (stride % alignof(uint32_t) != 0) {
    return Status::misaligned;
  }
  size_t offset;
  if (!checked_mul(index, stride, offset)) {
    return Status::overflow;
  }
  return backing.subrange(offset, bytes, output);
}

Status slice_inputs(const Operands& source, Strides stride, size_t index,
                    const Geometry& geometry, Operands& result) {
  Status status = slice(source.a, geometry.a_bytes, stride.a, index, result.a);
  if (status != Status::ok) {
    return status;
  }
  status = slice(source.b, geometry.b_bytes, stride.b, index, result.b);
  if (status != Status::ok) {
    return status;
  }
  status = slice(source.scale_a, geometry.scale_a_bytes, stride.scale_a, index, result.scale_a);
  if (status != Status::ok) {
    return status;
  }
  status = slice(source.scale_b, geometry.scale_b_bytes, stride.scale_b, index, result.scale_b);
  if (status != Status::ok) {
    return status;
  }
  return slice(source.selectors, geometry.sparse_bytes, stride.selectors, index, result.selectors);
}

Status slice_output(const Destination& source, Strides stride, size_t index,
                    uint32_t count, Problem problem, Destination& result) {
  size_t bytes;
  Status status = matrix_bytes(problem.rows, problem.cols, source.leading, bytes);
  if (status != Status::ok) {
    return status;
  }
  if (count > 1 && stride.result < bytes) {
    return Status::overlap;
  }
  result = source;
  status = slice(source.result, bytes, stride.result, index, result.result);
  if (status != Status::ok) {
    return status;
  }
  bytes = 0;
  if (source.transform.beta != 0) {
    status = matrix_bytes(problem.rows, problem.cols, source.residual_leading, bytes);
    if (status != Status::ok) {
      return status;
    }
  }
  status = slice(source.residual, bytes, stride.residual, index, result.residual);
  if (status != Status::ok) {
    return status;
  }
  bytes = 0;
  if (!source.bias.absent()) {
    status = matrix_bytes(1, problem.cols, problem.cols, bytes);
    if (status != Status::ok) {
      return status;
    }
  }
  return slice(source.bias, bytes, stride.bias, index, result.bias);
}

struct Access {
  kernels::Region region;
  bool write;

  static bool ordered(const Access& a, const Access& b) {
    return a.region.start < b.region.start;
  }
};

void add_read(std::vector<Access>& accesses, Buffer buffer) {
  if (!buffer.absent()) {
    accesses.push_back({buffer.region(), false});
  }
}

Status validate(kernels::Span<const Record> records) {
  std::vector<Access> accesses;
  for (size_t i = 0; i < records.size; ++i) {
    const Group& group = records[i].group;
    accesses.push_back({group.output.result.region(), true});
    add_read(accesses, group.inputs.a);
    add_read(accesses, group.inputs.b);
    add_read(accesses, group.inputs.scale_a);
    add_read(accesses, group.inputs.scale_b);
    add_read(accesses, group.inputs.selectors);
    add_read(accesses, group.output.residual);
    add_read(accesses, group.output.bias);
  }
  std::sort(accesses.begin(), accesses.end(), Access::ordered);
  // Regions have been checked and zero is not a valid device address.
  uintptr_t last_read = 0;
  uintptr_t last_write = 0;
  for (const Access& access : accesses) {
    uintptr_t start = access.region.start;
    uintptr_t last = start + (access.region.bytes - 1);
    if (start <= last_write || (access.write && start <= last_read)) {
      return Status::overlap;
    }
    if (access.write) {
      last_write = last;
    } else {
      last_read = std::max(last_read, last);
    }
  }
  return Status::ok;
}

Status model(const Geometry& geometry, Tiling tiling, Budget budget, Estimate& output) {
  if (budget.warps == 0 || budget.max_height == 0 || budget.max_partitions == 0) {
    return Status::invalid_argument;
  }
  if (tiling.partitions > budget.max_partitions || tiling.group_height > budget.max_height) {
    return Status::invalid_shape;
  }
  Work work;
  Status status = Work::plan(geometry, tiling, work);
  if (status != Status::ok) {
    return status;
  }
  Estimate value;
  value.tiling = tiling;
  Counts counts = work.counts();
  status = counts.workspace_bytes(value.scratch_bytes);
  if (status != Status::ok) {
    return status;
  }
  if (value.scratch_bytes > budget.scratch_bytes) {
    return Status::insufficient_storage;
  }
  size_t longest = geometry.steps;
  size_t merge_terms = 0;
  switch (tiling.algorithm) {
  case Algorithm::direct:
    break;
  case Algorithm::split_k:
    longest = ceil_div(geometry.steps, tiling.partitions);
    merge_terms = tiling.partitions;
    break;
  case Algorithm::stream_k: {
    longest = ceil_div(work.iterations(), tiling.partitions);
    size_t shortest = work.iterations() / tiling.partitions;
    merge_terms = std::min<size_t>(tiling.partitions, 1 + ceil_div(geometry.steps - 1, shortest));
    break;
  }
  }
  size_t merge_steps;
  if (!checked_mul(ceil_div(counts.tasks, budget.warps), longest, value.multiply_steps)
      || !checked_mul(ceil_div(counts.reductions, budget.warps), merge_terms, merge_steps)
      || !checked_mul(merge_steps, budget.reduction_cost, value.reduction_steps)
      || !checked_add(value.multiply_steps, value.reduction_steps, value.cost)) {
    return Status::overflow;
  }
  output = value;
  return Status::ok;
}

bool better(Estimate candidate, Estimate prior) {
  if (candidate.cost != prior.cost) {
    return candidate.cost < prior.cost;
  }
  if (candidate.scratch_bytes != prior.scratch_bytes) {
    return candidate.scratch_bytes < prior.scratch_bytes;
  }
  return candidate.tiling.partitions < prior.tiling.partitions;
}

} // namespace

Status Strided::member(size_t index, Group& output) const {
  if (index >= count) {
    return Status::invalid_argument;
  }
  Geometry geometry;
  Status status = Geometry::compute(base.problem, geometry);
  if (status != Status::ok) {
    return status;
  }
  Group group;
  group.problem = base.problem;
  group.tiling = base.tiling;
  status = slice_inputs(base.inputs, stride, index, geometry, group.inputs);
  if (status != Status::ok) {
    return status;
  }
  status = slice_output(base.output, stride, index, count, group.problem, group.output);
  if (status != Status::ok) {
    return status;
  }
  Work work;
  status = group.check(geometry, work);
  if (status == Status::ok) {
    output = group;
  }
  return status;
}

Status estimate(Problem problem, Tiling tiling, Budget budget, Estimate& result) {
  Geometry geometry;
  Status status = Geometry::compute(problem, geometry);
  if (status != Status::ok) {
    return status;
  }
  return model(geometry, tiling, budget, result);
}

Status choose(Problem problem, Budget budget, Estimate& result) {
  Geometry geometry;
  Status status = Geometry::compute(problem, geometry);
  if (status != Status::ok) {
    return status;
  }
  Tiling tiling;
  tiling.group_height = std::min<size_t>(budget.max_height, geometry.rows_per_grid);
  Estimate best;
  status = model(geometry, tiling, budget, best);
  if (status != Status::ok) {
    return status;
  }

  auto consider = [&](Algorithm algorithm, size_t parts) {
    if (parts < 2 || parts > budget.max_partitions || parts > budget.warps) {
      return;
    }
    Estimate candidate;
    tiling.algorithm = algorithm;
    tiling.partitions = static_cast<uint32_t>(parts);
    if (model(geometry, tiling, budget, candidate) == Status::ok && better(candidate, best)) {
      best = candidate;
    }
  };
  // Cover occupancy limits and the workspace-constrained knee without
  // iterating over a potentially very large K dimension.
  size_t tasks = std::min(budget.warps, budget.max_partitions);
  size_t slots = budget.scratch_bytes / partial_bytes;
  size_t split_limit = std::min({tasks, geometry.steps, slots / geometry.tiles});
  size_t stream_limit = std::min(tasks, slots / 2 + 1);
  consider(Algorithm::split_k, split_limit);
  consider(Algorithm::split_k, tasks / geometry.tiles);
  consider(Algorithm::split_k, ceil_div(tasks, geometry.tiles));
  consider(Algorithm::stream_k, stream_limit);
  consider(Algorithm::stream_k, tasks);
  for (uint64_t parts = 2; parts <= tasks; parts *= 2) {
    consider(Algorithm::split_k, parts);
    consider(Algorithm::stream_k, parts);
  }
  result = best;
  return Status::ok;
}

Status Plan::append(const Group& group) {
  if (records_.size() == UINT32_MAX) {
    return Status::overflow;
  }
  Geometry geometry;
  Work work;
  Status status = group.check(geometry, work);
  if (status != Status::ok) {
    return status;
  }
  Counts updated;
  status = counts().advance(work.counts(), updated);
  if (status != Status::ok) {
    return status;
  }
  size_t cells;
  size_t steps = work.iterations();
  if (!checked_mul(group.problem.rows, group.problem.cols, cells)
      || !checked_add(stats_.output_tiles, geometry.tiles, stats_.output_tiles)
      || !checked_add(stats_.tile_steps, steps, stats_.tile_steps)
      || !checked_add(stats_.logical_cells, cells, stats_.logical_cells)
      || (group.problem.sparse() && !checked_add(stats_.sparse_steps, steps, stats_.sparse_steps))
      || (group.problem.scaled() && !checked_add(stats_.scaled_steps, steps, stats_.scaled_steps))) {
    return Status::overflow;
  }
  records_.push_back({group, updated});
  return Status::ok;
}

Status Plan::finalize() const {
  Resources memory;
  Status status = resources(1, memory);
  if (status != Status::ok) {
    return status;
  }
  return validate(table());
}

Status Plan::build(kernels::Span<const Group> groups, Plan& result) {
  if (groups.size == 0) {
    return Status::invalid_shape;
  }
  if (groups.size > UINT32_MAX) {
    return Status::overflow;
  }
  Status status = groups.check(groups.size);
  if (status != Status::ok) {
    return status;
  }
  Plan plan;
  for (size_t i = 0; i < groups.size; ++i) {
    status = plan.append(groups[i]);
    if (status != Status::ok) {
      return status;
    }
  }
  status = plan.finalize();
  if (status == Status::ok) {
    result = std::move(plan);
  }
  return status;
}

Status Plan::batches(kernels::Span<const Strided> batches, Plan& result) {
  if (batches.size == 0) {
    return Status::invalid_shape;
  }
  Status status = batches.check(batches.size);
  if (status != Status::ok) {
    return status;
  }
  size_t members = 0;
  Group group;
  for (size_t i = 0; i < batches.size; ++i) {
    const Strided& batch = batches[i];
    if (!batch.count) {
      return Status::invalid_shape;
    }
    if (!checked_add(members, batch.count, members) || members > UINT32_MAX) {
      return Status::overflow;
    }
    // Detect truncated backing allocations before expanding a large batch.
    status = batch.member(batch.count - 1, group);
    if (status != Status::ok) {
      return status;
    }
  }
  Plan plan;
  for (size_t i = 0; i < batches.size; ++i) {
    for (size_t member = 0; member < batches[i].count; ++member) {
      status = batches[i].member(member, group);
      if (status != Status::ok) {
        return status;
      }
      status = plan.append(group);
      if (status != Status::ok) {
        return status;
      }
    }
  }
  status = plan.finalize();
  if (status == Status::ok) {
    result = std::move(plan);
  }
  return status;
}

Status Plan::resources(uint32_t max_blocks, Resources& result) const {
  if (!max_blocks || records_.empty()) {
    return Status::invalid_shape;
  }
  Counts total = counts();
  Resources memory;
  Status status = total.workspace_bytes(memory.scratch_bytes);
  if (status != Status::ok) {
    return status;
  }
  memory.multiply_blocks = std::min<uint64_t>(max_blocks, total.tasks);
  memory.reduce_blocks = std::min<uint64_t>(max_blocks, total.reductions);
  uint32_t blocks = std::max(memory.multiply_blocks, memory.reduce_blocks);
  if (blocks > UINT32_MAX / warp_size
      || !checked_mul(blocks * warp_size, sizeof(uint32_t), memory.report_bytes)
      || !checked_mul(records_.size(), sizeof(Record), memory.table_bytes)) {
    return Status::overflow;
  }
  result = memory;
  return Status::ok;
}

Status Plan::bind(uint32_t max_blocks, Buffer table, Buffer scratch, Buffer reports,
                  Launches& result) const {
  Resources memory;
  Status status = resources(max_blocks, memory);
  if (status != Status::ok) {
    return status;
  }
  Launches launches{};
  Dispatch dispatch{reports, memory.multiply_blocks, warp_size};
  launches.multiply = {dispatch, table, scratch, counts(),
                       static_cast<uint32_t>(records_.size()), Phase::multiply};
  status = launches.multiply.check();
  if (status != Status::ok) {
    return status;
  }
  for (const Record& record : records_) {
    if (launches.multiply.overlaps(record.group)) {
      return Status::overlap;
    }
  }
  if (launches.needs_reduce()) {
    launches.reduce = launches.multiply;
    launches.reduce.phase = Phase::reduce;
    launches.reduce.dispatch.blocks = memory.reduce_blocks;
    status = launches.reduce.check();
    if (status != Status::ok) {
      return status;
    }
  }
  result = launches;
  return Status::ok;
}

} // namespace aigpu::blas::wmma

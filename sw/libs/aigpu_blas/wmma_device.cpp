// SPDX-License-Identifier: Apache-2.0
#include "group.hpp"

#include <vx_spawn2.h>
#include <vx_tensor.h>

namespace vt = vortex::tensor;
using namespace aigpu::blas::wmma;

static_assert(sizeof(uintptr_t) == 8);
static_assert(VX_CFG_NUM_THREADS == warp_size);

namespace {

struct Tile {
  const Problem& problem;
  const Operands& inputs;
  const Destination& output;
  const Geometry& geometry;
  size_t row;
  size_t col;
  size_t begin;
  size_t end;
  aigpu::kernels::Span<uint32_t> partial;
};

template <typename Element, bool Sparse>
Status multiply(const Tile& tile) {
  const auto& inputs = tile.inputs;
  const auto& output = tile.output;
  const auto& geometry = tile.geometry;
  size_t tile_row = tile.row;
  size_t tile_col = tile.col;
  constexpr bool integer = Element::id == vt::int8::id;
  using Accumulator = std::conditional_t<integer, vt::int32, vt::fp32>;
  using Context = vt::wmma_context<warp_size, Element, Accumulator, Sparse>;
  using Input = typename Context::input_t;
  using Shape = vt::wmma_config_t<warp_size, Element, Accumulator>;
  static_assert(Context::tileM == tile_m && Context::tileN == tile_n);
  static_assert(Context::tileK * sizeof(Input) == bytes_per_row_tile);
  static_assert(Shape::tcM == 4 && Shape::tcN == 2 && Shape::n_steps == 4);

  size_t a_stride = geometry.a_line_bytes / sizeof(Input);
  size_t b_stride = geometry.b_line_bytes / sizeof(Input);
  size_t first_row = tile_row * tile_m;
  size_t first_col = tile_col * tile_n;
  auto a = inputs.a.as<const Input>().data + first_row * a_stride;
  auto b = inputs.b.as<const Input>().data + first_col * b_stride;
  typename Context::fragment_a fragment_a;
  typename Context::fragment_b fragment_b;
  typename Context::fragment_acc accum;
  Context::fill_fragment(accum, 0);
  for (size_t step = tile.begin; step < tile.end; ++step) {
    size_t row_section = tile_row * geometry.steps + step;
    if constexpr (Sparse) {
      auto masks = inputs.selectors.as<const uint32_t>().data;
      Context::load_sp_metadata(fragment_a, masks + row_section * Context::meta_stride);
    }
    if constexpr (Context::input_is_mx) {
      size_t col_section = tile_col * geometry.steps + step;
      auto scales_a = inputs.scale_a.as<const uint32_t>().data;
      auto scales_b = inputs.scale_b.as<const uint32_t>().data;
      Context::load_mx_metadata(fragment_a, scales_a + row_section * warp_size);
      Context::load_mx_metadata(fragment_b, scales_b + col_section * warp_size);
    }
    constexpr size_t a_step = Sparse ? Context::tileK / 2 : Context::tileK;
    Context::template load_matrix_sync<vt::row_major>(fragment_a, a + step * a_step, a_stride);
    Context::template load_matrix_sync<vt::col_major>(fragment_b, b + step * Context::tileK, b_stride);
    Context::mma_sync(accum, fragment_a, fragment_b, accum);
  }

  Status status = Status::ok;
  size_t lane = threadIdx.x;
  // Each lane owns a 2 by 4 fragment. Crop before loading optional epilogue operands.
  for (size_t index = 0; index < Context::fragment_acc::NR; ++index) {
    size_t row = first_row + lane / Shape::tcN + index / Shape::n_steps * Shape::tcM;
    size_t col = first_col + lane % Shape::tcN + index % Shape::n_steps * Shape::tcN;
    if (!tile.partial.empty()) {
      size_t cell = (row - first_row) * tile_n + col - first_col;
      uint32_t raw;
      __builtin_memcpy(&raw, &accum.data[index], sizeof(raw));
      tile.partial[cell] = raw;
      if constexpr (!integer) {
        if (!aigpu::kernels::finite(accum.data[index])) {
          status = Status::nonfinite;
        }
      }
    } else if (row < tile.problem.rows && col < tile.problem.cols) {
      if constexpr (integer) {
        int32_t value;
        __builtin_memcpy(&value, &accum.data[index], sizeof(value));
        output.result.as<int32_t>()[row * output.leading + col] = value;
      } else {
        Status current = output.store(row, col, accum.data[index]);
        if (status == Status::ok) {
          status = current;
        }
      }
    }
  }
  return status;
}

template <typename Element>
inline Status select_sparsity(const Tile& tile) {
  if (tile.problem.sparse()) {
    return multiply<Element, true>(tile);
  }
  return multiply<Element, false>(tile);
}

Status issue(const Tile& tile) {
  const Problem& problem = tile.problem;
  switch (problem.format) {
  case Format::tf32:
    return select_sparsity<vt::tf32>(tile);
  case Format::f16:
    return select_sparsity<vt::fp16>(tile);
  case Format::bf16:
    return select_sparsity<vt::bf16>(tile);
  case Format::e4m3fn:
    if (problem.scaled()) {
      return select_sparsity<vt::mxfp8>(tile);
    }
    return select_sparsity<vt::fp8>(tile);
  case Format::e5m2:
    if (problem.scaled()) {
      return select_sparsity<vt::mxbf8>(tile);
    }
    return select_sparsity<vt::bf8>(tile);
  case Format::e2m1:
    if (problem.scaling == Scaling::nvfp4) {
      return select_sparsity<vt::nvfp4>(tile);
    }
    return select_sparsity<vt::mxfp4>(tile);
  case Format::i8:
    return select_sparsity<vt::int8>(tile);
  default:
    return Status::unsupported;
  }
}

bool matches(const Dispatch& dispatch) {
  return dispatch.matches(gridDim.x, gridDim.y, gridDim.z, blockDim.x, blockDim.y, blockDim.z);
}

} // namespace

__kernel void aigpu_gemm(const Gemm* __UNIFORM__ args) {
  Geometry geometry;
  if (!matches(args->dispatch) || args->check(geometry) != Status::ok) {
    return;
  }
  Status status = Status::ok;
  for (size_t tile = blockIdx.x; tile < geometry.tiles; tile += args->dispatch.blocks) {
    size_t row;
    size_t col;
    Status current = geometry.tile_origin(tile, args->group_height, row, col);
    if (current == Status::ok) {
      current = issue({args->problem, args->inputs, args->output, geometry,
                       row, col, 0, geometry.steps, {}});
    }
    if (status == Status::ok) {
      status = current;
    }
  }
  args->dispatch.report(blockIdx.x * warp_size + threadIdx.x, status);
}

namespace {

Status run_product(const Assignment& assignment, Partials scratch) {
  const Group& group = *assignment.group;
  Cursor cursor;
  Status status = assignment.work.start(assignment.index, cursor);
  if (status != Status::ok) {
    return status;
  }
  while (!cursor.done()) {
    Segment segment = assignment.work.next(cursor);
    size_t row;
    size_t col;
    Status current = assignment.geometry.tile_origin(segment.tile, group.tiling.group_height, row, col);
    if (current != Status::ok) {
      return current;
    }
    aigpu::kernels::Span<uint32_t> partial;
    if (segment.partial()) {
      current = scratch.tile(assignment.base + segment.slot, partial);
      if (current != Status::ok) {
        return current;
      }
    }
    current = issue({group.problem, group.inputs, group.output, assignment.geometry,
                     row, col, segment.first_k, segment.last_k, partial});
    // A failing lane must still join the remaining warp-wide operations.
    if (status == Status::ok) {
      status = current;
    }
  }
  return status;
}

Status run_merge(const Assignment& assignment, Partials scratch) {
  Merge range;
  Status status = assignment.work.merge(assignment.index, range);
  if (status != Status::ok || !range.active()) {
    return status;
  }
  const Group& group = *assignment.group;
  size_t tile_row;
  size_t tile_col;
  status = assignment.geometry.tile_origin(range.tile, group.tiling.group_height, tile_row, tile_col);
  if (status != Status::ok) {
    return status;
  }
  size_t col = tile_col * tile_n + threadIdx.x;
  if (col < group.problem.cols) {
    for (size_t i = 0; i < tile_m; ++i) {
      size_t row = tile_row * tile_m + i;
      if (row < group.problem.rows) {
        Status current = scratch.reduce(assignment, range, row, col);
        if (status == Status::ok) {
          status = current;
        }
      }
    }
  }
  return status;
}

} // namespace

__kernel void aigpu_grouped_gemm(const Invocation* __UNIFORM__ args) {
  if (!matches(args->dispatch) || args->check() != Status::ok) {
    return;
  }
  auto records = args->table.as<const Record>();
  Partials scratch{args->scratch.as<uint32_t>()};
  size_t limit = args->counts.entries(args->phase);
  Status status = Status::ok;
  for (size_t item = blockIdx.x; item < limit;) {
    Assignment assignment;
    Status current = args->lookup(records, item, assignment);
    if (current == Status::ok) {
      if (args->phase == Phase::multiply) {
        current = run_product(assignment, scratch);
      } else {
        current = run_merge(assignment, scratch);
      }
    }
    if (status == Status::ok) {
      status = current;
    }
    if (limit - item <= args->dispatch.blocks) {
      break;
    }
    item += args->dispatch.blocks;
  }
  args->dispatch.report(blockIdx.x * warp_size + threadIdx.x, status);
}

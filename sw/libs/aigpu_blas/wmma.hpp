// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_quant/dispatch.hpp"
#include "../aigpu_quant/planes.hpp"

namespace aigpu::blas::wmma {

using kernels::Buffer;
using kernels::Dispatch;
using kernels::Status;
using quant::Format;
using quant::Scaling;

constexpr uint32_t warp_size = 8;
constexpr size_t tile_m = 8;
constexpr size_t tile_n = 8;
constexpr size_t bytes_per_row_tile = 32;
constexpr size_t bytes_per_scale_tile = 32;

enum class Policy : uint8_t { dense, require_sparse, prune };
enum class Activation : uint8_t { identity, relu, clamp };

struct Problem {
  uint32_t rows = 0;
  uint32_t cols = 0;
  uint32_t depth = 0;
  Format format = Format::f16;
  Scaling scaling = Scaling::uniform;
  Policy policy = Policy::dense;
  uint8_t reserved = 0;

  bool integer() const {
    return format == Format::i8;
  }

  bool sparse() const {
    return policy != Policy::dense;
  }

  bool scaled() const {
    return scaling != Scaling::uniform;
  }

  Status check() const {
    if (reserved != 0 || (policy != Policy::dense && policy != Policy::require_sparse
                          && policy != Policy::prune)) {
      return Status::invalid_argument;
    }
    if (rows == 0 || cols == 0 || depth == 0) {
      return Status::invalid_shape;
    }
    if (integer() && depth > INT32_MAX / 16384) {
      return Status::overflow;
    }
    switch (format) {
    case Format::f16:
    case Format::bf16:
    case Format::tf32:
    case Format::i8:
      return !scaled() ? Status::ok : Status::unsupported;
    case Format::e4m3fn:
    case Format::e5m2:
      return !scaled() || scaling == Scaling::mx ? Status::ok : Status::unsupported;
    case Format::e2m1:
      return scaling == Scaling::mx || scaling == Scaling::nvfp4 ? Status::ok : Status::unsupported;
    default:
      return Status::unsupported;
    }
  }
};

struct Geometry {
  size_t tile_k = 0;
  size_t rows_per_grid = 0;
  size_t cols_per_grid = 0;
  size_t steps = 0;
  size_t tiles = 0;
  size_t a_line_bytes = 0;
  size_t b_line_bytes = 0;
  size_t a_bytes = 0;
  size_t b_bytes = 0;
  size_t scale_a_bytes = 0;
  size_t scale_b_bytes = 0;
  size_t sparse_tile_bytes = 0;
  size_t sparse_bytes = 0;

  static Status compute(Problem problem, Geometry& result) {
    Status status = problem.check();
    if (status != Status::ok) {
      return status;
    }
    Geometry geometry;
    geometry.tile_k = bytes_per_row_tile * 8 / quant::encoding(problem.format).bits;
    geometry.rows_per_grid = kernels::ceil_div(problem.rows, tile_m);
    geometry.cols_per_grid = kernels::ceil_div(problem.cols, tile_n);
    geometry.steps = kernels::ceil_div(problem.depth, geometry.tile_k);
    size_t rows;
    size_t cols;
    if (!kernels::checked_mul(geometry.rows_per_grid, tile_m, rows)
        || !kernels::checked_mul(geometry.cols_per_grid, tile_n, cols)
        || !kernels::checked_mul(geometry.rows_per_grid, geometry.cols_per_grid, geometry.tiles)
        || !kernels::checked_mul(geometry.steps, bytes_per_row_tile, geometry.b_line_bytes)) {
      return Status::overflow;
    }
    geometry.a_line_bytes = geometry.b_line_bytes / (problem.sparse() ? 2 : 1);
    if (!kernels::checked_mul(rows, geometry.a_line_bytes, geometry.a_bytes)
        || !kernels::checked_mul(cols, geometry.b_line_bytes, geometry.b_bytes)) {
      return Status::overflow;
    }
    size_t a_sections;
    size_t b_sections;
    if (!kernels::checked_mul(geometry.rows_per_grid, geometry.steps, a_sections)
        || !kernels::checked_mul(geometry.cols_per_grid, geometry.steps, b_sections)) {
      return Status::overflow;
    }
    if (problem.scaled()) {
      if (!kernels::checked_mul(a_sections, bytes_per_scale_tile, geometry.scale_a_bytes)
          || !kernels::checked_mul(b_sections, bytes_per_scale_tile, geometry.scale_b_bytes)) {
        return Status::overflow;
      }
    }
    if (problem.sparse()) {
      geometry.sparse_tile_bytes = kernels::maximum<size_t>(32, geometry.tile_k);
      if (!kernels::checked_mul(a_sections, geometry.sparse_tile_bytes, geometry.sparse_bytes)) {
        return Status::overflow;
      }
    }
    result = geometry;
    return Status::ok;
  }

  /// Group nearby output rows to reuse B while cycling through columns.
  Status tile_origin(size_t tile, size_t group_height, size_t& row, size_t& col) const {
    if (tile >= tiles || group_height == 0 || group_height > rows_per_grid || cols_per_grid == 0) {
      return Status::invalid_shape;
    }
    size_t group_tiles = group_height * cols_per_grid;
    size_t group_row = tile / group_tiles * group_height;
    size_t active = kernels::minimum(group_height, rows_per_grid - group_row);
    size_t within = tile % group_tiles;
    row = group_row + within % active;
    col = within / active;
    return Status::ok;
  }
};

struct OutputTransform {
  float alpha = 1;
  float beta = 0;
  float lower = 0;
  float upper = 0;
  Activation activation = Activation::identity;
  uint8_t reserved[3]{};

  Status check(bool integer) const {
    if (reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(alpha) || !kernels::finite(beta)
        || !kernels::finite(lower) || !kernels::finite(upper)) {
      return Status::nonfinite;
    }
    if (integer && (alpha != 1 || beta != 0 || activation != Activation::identity)) {
      return Status::unsupported;
    }
    if (activation == Activation::clamp) {
      return lower <= upper ? Status::ok : Status::invalid_argument;
    }
    if (lower != 0 || upper != 0
        || (activation != Activation::identity && activation != Activation::relu)) {
      return Status::invalid_argument;
    }
    return Status::ok;
  }

  float activate(float value) const {
    if (activation == Activation::relu) {
      return value < 0 ? 0 : value;
    }
    if (activation == Activation::clamp) {
      return kernels::maximum(lower, kernels::minimum(upper, value));
    }
    return value;
  }
};

struct alignas(8) Operands {
  Buffer a;
  Buffer b;
  Buffer scale_a;
  Buffer scale_b;
  Buffer selectors;

  Status check(const Geometry& geometry) const {
    Status status = a.check(geometry.a_bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    status = b.check(geometry.b_bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    status = scale_a.check(geometry.scale_a_bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    status = scale_b.check(geometry.scale_b_bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    return selectors.check(geometry.sparse_bytes, 4);
  }

  bool overlaps(kernels::Region out) const {
    return a.region().overlaps(out) || b.region().overlaps(out)
        || scale_a.region().overlaps(out) || scale_b.region().overlaps(out)
        || selectors.region().overlaps(out);
  }
};

inline Status matrix_bytes(size_t rows, size_t cols, size_t leading, size_t& bytes) {
  if (rows == 0 || cols == 0) {
    return Status::invalid_shape;
  }
  if (leading < cols) {
    return Status::invalid_layout;
  }
  size_t count;
  if (!kernels::checked_mul(rows - 1, leading, count)
      || !kernels::checked_add(count, cols, count)
      || !kernels::checked_mul(count, 4, bytes)) {
    return Status::overflow;
  }
  return Status::ok;
}

/// Pitched, logical-size output and optional FP32 epilogue operands.
struct alignas(8) Destination {
  Buffer result;
  Buffer residual;
  Buffer bias;
  uint32_t leading = 0;
  uint32_t residual_leading = 0;
  OutputTransform transform;
  float tensor_scale = 1;

  bool overlaps(kernels::Region other) const {
    return result.region().overlaps(other) || residual.region().overlaps(other)
        || bias.region().overlaps(other);
  }

  Status check(Problem problem) const {
    Status status = transform.check(problem.integer());
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::finite(tensor_scale) || tensor_scale <= 0) {
      return Status::invalid_argument;
    }
    if (problem.integer() && (tensor_scale != 1 || !bias.absent())) {
      return Status::unsupported;
    }
    size_t bytes;
    status = matrix_bytes(problem.rows, problem.cols, leading, bytes);
    if (status != Status::ok) {
      return status;
    }
    status = result.check(bytes, 4);
    if (status != Status::ok) {
      return status;
    }
    if (transform.beta != 0) {
      status = matrix_bytes(problem.rows, problem.cols, residual_leading, bytes);
      if (status != Status::ok) {
        return status;
      }
      status = residual.check(bytes, 4);
      if (status != Status::ok) {
        return status;
      }
    } else if (!residual.absent() || residual_leading != 0) {
      return Status::invalid_argument;
    }
    if (!bias.absent()) {
      status = matrix_bytes(1, problem.cols, problem.cols, bytes);
      if (status != Status::ok) {
        return status;
      }
      status = bias.check(bytes, 4);
      if (status != Status::ok) {
        return status;
      }
    }
    if (residual.region().overlaps(result.region()) || bias.region().overlaps(result.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status store(size_t row, size_t col, float accumulator) const {
    if (!kernels::finite(accumulator)) {
      return Status::nonfinite;
    }
    float value = (accumulator * tensor_scale) * transform.alpha;
    if (transform.beta != 0) {
      size_t index = row * residual_leading + col;
      float prior = residual.as<const float>()[index];
      if (!kernels::finite(prior)) {
        return Status::nonfinite;
      }
      value += prior * transform.beta;
    }
    if (!bias.absent()) {
      float offset = bias.as<const float>()[col];
      if (!kernels::finite(offset)) {
        return Status::nonfinite;
      }
      value += offset;
    }
    if (!kernels::finite(value)) {
      return Status::overflow;
    }
    result.as<float>()[row * leading + col] = transform.activate(value);
    return Status::ok;
  }
};

inline Status validate_product(Problem problem, const Operands& inputs, const Destination& output,
                               Geometry& geometry) {
  Status status = Geometry::compute(problem, geometry);
  if (status != Status::ok) {
    return status;
  }
  status = inputs.check(geometry);
  if (status != Status::ok) {
    return status;
  }
  status = output.check(problem);
  if (status != Status::ok) {
    return status;
  }
  return inputs.overlaps(output.result.region()) ? Status::overlap : Status::ok;
}

struct alignas(8) Gemm {
  Dispatch dispatch;
  Problem problem;
  Operands inputs;
  Destination output;
  uint32_t group_height = 1;
  uint32_t reserved = 0;

  Status check(Geometry& geometry) const {
    Status status = dispatch.check();
    if (status != Status::ok) {
      return status;
    }
    if (dispatch.lanes != warp_size || reserved != 0) {
      return Status::invalid_argument;
    }
    status = validate_product(problem, inputs, output, geometry);
    if (status != Status::ok) {
      return status;
    }
    if (group_height == 0 || group_height > geometry.rows_per_grid
        || dispatch.blocks > geometry.tiles) {
      return Status::invalid_shape;
    }
    if (inputs.overlaps(dispatch.reports.region()) || output.overlaps(dispatch.reports.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

static_assert(sizeof(Problem) == 16 && sizeof(Operands) == 80 && sizeof(Destination) == 80);
static_assert(offsetof(Gemm, inputs) == 40 && offsetof(Gemm, output) == 120);
static_assert(sizeof(Gemm) == 208);

} // namespace aigpu::blas::wmma

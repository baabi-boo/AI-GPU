// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/pack_wmma.hpp"
#include "aigpu_quant/quantize.hpp"
#include "check.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <utility>
#include <vector>

using namespace aigpu::kernels;
using namespace aigpu::blas::wmma;
namespace q = aigpu::quant;

namespace {

uint8_t choose(const float (&values)[4], Format format) {
  std::array<unsigned, 4> order{0, 1, 2, 3};
  auto larger = [&](unsigned a, unsigned b) { return std::abs(values[a]) > std::abs(values[b]); };
  size_t step = format == Format::tf32 ? 2 : 4;
  uint8_t selected = 0;
  for (size_t i = 0; i < 4; i += step) {
    std::stable_sort(order.begin() + i, order.begin() + i + step, larger);
    for (size_t j = i; j < i + step / 2; ++j) {
      selected |= 1u << order[j];
    }
  }
  return selected;
}

void verify(size_t rows, size_t depth, q::Specification spec) {
  size_t pitch = rows + 3;
  std::vector<float> memory(depth * pitch, NAN);
  Matrix<float> matrix{{memory.data(), memory.size()}, rows, depth, pitch, Layout::column_major};
  for (size_t row = 0; row < rows; ++row) {
    for (size_t k = 0; k < depth; ++k) {
      int base = static_cast<int>((k * 19 + row * 11 + k / 3) % 23) - 11;
      int e = static_cast<int>((k / 16 + row) % 9) - 3;
      matrix(row, k) = std::ldexp(static_cast<float>(base), e);
    }
  }
  q::Shape shape{rows, depth, Layout::row_major, spec};
  q::Capacity capacity;
  REQUIRE(q::storage_for(shape, capacity) == Status::ok);
  std::vector<uint8_t> data(capacity.data_bytes);
  std::vector<uint8_t> scales(capacity.scale_bytes);
  q::Output planes{shape, {data.data(), data.size()}, {scales.data(), scales.size()}};
  REQUIRE(q::quantize(matrix.read_only(), planes).status == Status::ok);
  q::Reader reference;
  REQUIRE(q::Reader::open(planes.read_only(), reference) == Status::ok);
  Panel dense;
  Panel right;
  Panel pruned;
  REQUIRE(Panel::from_planes(Side::left, planes.read_only(), Policy::dense, dense) == Status::ok);
  REQUIRE(Panel::from_float(Side::right, matrix.transpose().read_only(), spec, Policy::dense, right)
          == Status::ok);
  REQUIRE(Panel::from_float(Side::left, matrix.read_only(), spec, Policy::prune, pruned) == Status::ok);
  REQUIRE(right.values() == dense.values() && right.scales() == dense.scales());
  REQUIRE(pruned.scales() == dense.scales());
  REQUIRE(pruned.values().size() * 2 == dense.values().size());
  REQUIRE(pruned.depth() == depth && pruned.lines() == rows);
  REQUIRE(!pruned.selectors().empty() && dense.selectors().empty());
  Pruning expected;
  for (size_t row = 0; row < rows; ++row) {
    for (size_t k = 0; k < depth; k += 4) {
      float values[4]{};
      for (size_t i = 0; i < 4 && k + i < depth; ++i) {
        values[i] = reference(row, k + i);
      }
      uint8_t mask = 0;
      REQUIRE(pruned.mask(row, k / 4, mask) == Status::ok);
      REQUIRE(mask == choose(values, spec.format));
      for (size_t i = 0; i < 4 && k + i < depth; ++i) {
        float actual;
        REQUIRE(dense.get(row, k + i, actual) == Status::ok);
        REQUIRE(actual == values[i]);
        REQUIRE(right.get(row, k + i, actual) == Status::ok);
        REQUIRE(actual == values[i]);
        REQUIRE(pruned.get(row, k + i, actual) == Status::ok);
        if (mask & (1u << i)) {
          REQUIRE(actual == values[i]);
          expected.retained_nonzero += values[i] != 0;
        } else {
          REQUIRE(actual == 0);
          expected.removed += values[i] != 0;
          expected.squared_error += static_cast<double>(values[i]) * values[i];
          expected.max_error = std::max(expected.max_error, std::abs(values[i]));
        }
      }
    }
  }
  auto stats = pruned.pruning();
  REQUIRE(stats.removed == expected.removed);
  REQUIRE(stats.retained_nonzero == expected.retained_nonzero);
  REQUIRE(stats.squared_error == expected.squared_error && stats.max_error == expected.max_error);

  Problem problem;
  float factor;
  REQUIRE(combine(pruned, right, problem, factor) == Status::ok);
  REQUIRE(factor == spec.tensor_scale * spec.tensor_scale);
  Geometry layout;
  REQUIRE(Geometry::compute(problem, layout) == Status::ok);
  REQUIRE(layout.a_bytes == pruned.values().size() * 4);
  REQUIRE(layout.b_bytes == right.values().size() * 4);
  REQUIRE(layout.sparse_bytes == pruned.selectors().size() * 4);
  REQUIRE(layout.scale_a_bytes == pruned.scales().size() * 4);
  REQUIRE(layout.scale_b_bytes == right.scales().size() * 4);
  for (size_t h = 1; h <= layout.rows_per_grid; ++h) {
    std::vector<int> count(layout.tiles);
    for (size_t tile = 0; tile < layout.tiles; ++tile) {
      size_t r;
      size_t c;
      REQUIRE(layout.tile_origin(tile, h, r, c) == Status::ok);
      REQUIRE(r < layout.rows_per_grid && c < layout.cols_per_grid);
      REQUIRE(++count[r * layout.cols_per_grid + c] == 1);
    }
  }

  uint8_t mask = 0;
  REQUIRE(dense.mask(0, 0, mask) == Status::unsupported);
  REQUIRE(pruned.mask(rows, 0, mask) == Status::invalid_argument);
  float invalid;
  REQUIRE(dense.get(0, depth, invalid) == Status::invalid_argument);
  REQUIRE(combine(right, pruned, problem, factor) == Status::invalid_shape);
  Panel strict = dense;
  auto status = Panel::from_planes(Side::left, planes.read_only(), Policy::require_sparse, strict);
  if (stats.removed != 0) {
    REQUIRE(status == Status::rejected);
    REQUIRE(strict.values() == dense.values());
  } else {
    REQUIRE(status == Status::ok);
    REQUIRE(strict.selectors() == pruned.selectors());
  }
}

void invalid_panels() {
  float floats[] = {1, -2, 0, 0, 1, -2, -3, 0};
  auto input = contiguous<const float>(view(floats).read_only(), 2, 4);
  Panel panel;
  REQUIRE(Panel::from_float(Side::right, input, {Format::i8}, Policy::prune, panel) == Status::unsupported);
  REQUIRE(Panel::from_float(Side::left, input, {Format::tf32}, Policy::require_sparse, panel)
          == Status::rejected);
  REQUIRE(Panel::from_float(Side::left, input, {Format::e3m2, Scaling::mx}, Policy::dense, panel)
          == Status::unsupported);
  REQUIRE(Panel::from_float(Side::left, input, {Format::i8, Scaling::uniform, 2}, Policy::dense, panel)
          == Status::unsupported);
  REQUIRE(Panel::from_float(Side(2), input, {Format::f16}, Policy::dense, panel) == Status::invalid_argument);
  REQUIRE(panel.values().empty());
  q::Input wrong{{1, 4, Layout::column_major, {Format::e2m1, Scaling::mx}}, {}, {}};
  REQUIRE(Panel::from_planes(Side::left, wrong, Policy::dense, panel) == Status::invalid_layout);
  wrong.shape.layout = Layout::row_major;
  REQUIRE(Panel::from_planes(Side::left, wrong, Policy::dense, panel) == Status::insufficient_storage);
  floats[0] = NAN;
  REQUIRE(Panel::from_float(Side::left, input, {Format::f16}, Policy::dense, panel) == Status::nonfinite);
  REQUIRE(panel.values().empty());
}

void invalid_launches() {
  Problem zero{};
  Problem bad_format{9, 1, 8, Format::e2m1, Scaling::uniform};
  Problem long_k{1, 1, 131072, Format::i8};
  REQUIRE(zero.check() == Status::invalid_shape);
  REQUIRE(bad_format.check() == Status::unsupported);
  REQUIRE(long_k.check() == Status::overflow);
  Geometry geometry;
  Problem huge{UINT32_MAX, UINT32_MAX, UINT32_MAX, Format::tf32};
  REQUIRE(Geometry::compute(huge, geometry) == Status::overflow);
  size_t bytes;
  REQUIRE(matrix_bytes(SIZE_MAX, 4, 9, bytes) == Status::overflow);
  Gemm valid;
  valid.dispatch = {{0x4000, 32}, 1, 8};
  valid.problem = {3, 4, 2, Format::f16};
  valid.inputs = {{0x1000, 256}, {0x2000, 256}, {}, {}, {}};
  valid.output = {{0x3000, 48}, {}, {}, 4, 0, {}, 1};
  REQUIRE(valid.check(geometry) == Status::ok);
  size_t row;
  size_t col;
  REQUIRE(geometry.tile_origin(0, 0, row, col) == Status::invalid_shape);
  REQUIRE(geometry.tile_origin(1, 1, row, col) == Status::invalid_shape);
  Gemm args = valid;
  args.dispatch.lanes = 4;
  REQUIRE(args.check(geometry) == Status::invalid_argument);
  args = valid;
  args.inputs.a.bytes -= 1;
  REQUIRE(args.check(geometry) == Status::insufficient_storage);
  args = valid;
  args.inputs.b.address += 1;
  REQUIRE(args.check(geometry) == Status::misaligned);
  args = valid;
  args.inputs.selectors = args.inputs.a;
  REQUIRE(args.check(geometry) == Status::invalid_argument);
  args = valid;
  args.output.result.address = 0x10fc;
  REQUIRE(args.check(geometry) == Status::overlap);
  args = valid;
  args.dispatch.reports.address = 0x3000;
  REQUIRE(args.check(geometry) == Status::overlap);
  args = valid;
  args.output.transform = {1, 1, 1, -1, Activation::clamp};
  REQUIRE(args.check(geometry) == Status::invalid_argument);
  args.output.transform = {1, 1, 0, 0, Activation::relu};
  REQUIRE(args.check(geometry) == Status::invalid_layout);
  args.output.residual_leading = 4;
  args.output.residual = args.output.result;
  REQUIRE(args.check(geometry) == Status::overlap);
  args.output.residual.address = 0x5000;
  REQUIRE(args.check(geometry) == Status::ok);
  args.output.transform.alpha = NAN;
  REQUIRE(args.check(geometry) == Status::nonfinite);
  args = valid;
  args.problem.format = Format::i8;
  args.output.bias = {0x5000, 16};
  REQUIRE(args.check(geometry) == Status::unsupported);
  args.output.bias = {};
  args.output.transform.activation = Activation::relu;
  REQUIRE(args.check(geometry) == Status::unsupported);
}

} // namespace

int main() {
  constexpr q::Specification specs[] = {
      {Format::i8}, {Format::f16}, {Format::bf16}, {Format::tf32}, {Format::e4m3fn},
      {Format::e5m2, Scaling::uniform, 0.5f}, {Format::e4m3fn, Scaling::mx},
      {Format::e5m2, Scaling::mx}, {Format::e2m1, Scaling::mx, 2},
      {Format::e2m1, Scaling::nvfp4, 0.25f}};
  for (auto spec : specs) {
    for (size_t rows : {1, 8, 17}) {
      for (size_t depth : {1, 3, 4, 7, 16, 19, 32, 35, 65, 130}) {
        verify(rows, depth, spec);
      }
    }
  }
  invalid_panels();
  invalid_launches();
  return check::done("WMMA packing");
}

// SPDX-License-Identifier: Apache-2.0
#include "af4s_matrix.hpp"

#include "fp4_sparse/tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <stdexcept>

namespace aigpu::quant {
namespace {

Shape column_weights(size_t rows, size_t cols) {
  return {rows, cols, Layout::column_major, {Format::e2m1, Scaling::mx, 1.0f}};
}

Capacity checked_capacity(Shape shape) {
  Capacity capacity;
  Status status = storage_for(shape, capacity);
  if (status != Status::ok) {
    throw std::invalid_argument(kernels::describe(status));
  }
  return capacity;
}

} // namespace

WeightMatrix::WeightMatrix(Shape shape)
    : shape_(shape)
    , capacity_(checked_capacity(shape)) {
  blocks_.weights.resize(capacity_.data_bytes);
  blocks_.scales.resize(capacity_.scale_bytes);
}

Input WeightMatrix::planes() const & {
  return {shape_,
          {blocks_.weights.data(), blocks_.weights.size()},
          {blocks_.scales.data(), blocks_.scales.size()}};
}

WeightMatrix WeightMatrix::from_float(Matrix<const float> matrix, Statistics* statistics) {
  Status status = matrix.check();
  if (status != Status::ok) {
    throw std::invalid_argument(kernels::describe(status));
  }
  WeightMatrix result(column_weights(matrix.rows, matrix.cols));
  auto& weights = result.blocks_.weights;
  auto& scales = result.blocks_.scales;
  Output output{result.shape_, {weights.data(), weights.size()}, {scales.data(), scales.size()}};
  Quantization conversion = quantize(matrix, output);
  if (conversion.status != Status::ok) {
    throw std::invalid_argument(kernels::describe(conversion.status));
  }
  if (statistics != nullptr) {
    *statistics = conversion.statistics;
  }
  return result;
}

std::vector<af4s::EncodedFrame> WeightMatrix::compress() const {
  std::vector<af4s::EncodedFrame> result;
  const size_t blocks = blocks_.block_count();
  result.reserve(kernels::ceil_div(blocks, af4s::max_blocks));
  for (size_t begin = 0; begin < blocks; begin += af4s::max_blocks) {
    size_t end = std::min(begin + af4s::max_blocks, blocks);
    auto weights = blocks_.weights.begin();
    auto scales = blocks_.scales.begin();
    af4s::Planes chunk;
    chunk.weights.assign(weights + begin * af4s::weight_bytes_per_block,
                         weights + end * af4s::weight_bytes_per_block);
    chunk.scales.assign(scales + begin, scales + end);
    result.emplace_back(af4s::encode(chunk));
  }
  return result;
}

WeightMatrix WeightMatrix::from_frames(size_t k, size_t n, const std::vector<af4s::Bytes>& frames) {
  Shape shape = column_weights(k, n);
  Capacity capacity = checked_capacity(shape);
  size_t blocks = capacity.scale_bytes;
  if (frames.size() != kernels::ceil_div(blocks, af4s::max_blocks)) {
    throw af4s::FormatError("AF4S frame count disagrees with B dimensions");
  }
  WeightMatrix matrix(shape);
  size_t cursor = 0;
  for (const auto& frame : frames) {
    af4s::Planes chunk = af4s::decode(frame);
    if (chunk.block_count() != std::min(blocks - cursor, af4s::max_blocks)) {
      throw af4s::FormatError("AF4S chunk does not end on its declared block boundary");
    }
    std::copy(chunk.weights.begin(), chunk.weights.end(),
              matrix.blocks_.weights.begin() + cursor * af4s::weight_bytes_per_block);
    std::copy(chunk.scales.begin(), chunk.scales.end(), matrix.blocks_.scales.begin() + cursor);
    cursor += chunk.block_count();
  }
  Reader reader;
  Status status = Reader::open(matrix.planes(), reader);
  if (status != Status::ok) {
    throw af4s::FormatError(kernels::describe(status));
  }
  return matrix;
}

StockPanel WeightMatrix::stock_panel(size_t first_k, size_t first_col, size_t k, size_t n) const {
  namespace layout = af4s::tcu_layout;
  if (k == 0 || n == 0 || first_k >= depth() || first_col >= columns()
      || k > depth() - first_k || n > columns() - first_col
      || first_k % layout::logical_k_per_tile != 0 || k % layout::logical_k_per_tile != 0
      || first_col % layout::b_tile_columns != 0 || n % layout::b_tile_columns != 0) {
    throw std::invalid_argument("unaligned or out-of-bounds B panel");
  }
  size_t column_blocks = k / layout::logical_k_per_tile;
  if (column_blocks > af4s::max_blocks / n) {
    throw std::invalid_argument("panel exceeds one stock metadata batch");
  }
  if (blocks_.scales.size() != capacity_.scale_bytes || blocks_.weights.size() != capacity_.data_bytes) {
    throw std::logic_error("missing matrix storage");
  }
  af4s::Planes panel;
  size_t count = n * column_blocks;
  panel.weights.reserve(count * af4s::weight_bytes_per_block);
  panel.scales.reserve(count);
  for (size_t column = first_col; column < first_col + n; ++column) {
    size_t first = column * capacity_.scales_per_line + first_k / layout::logical_k_per_tile;
    auto scales = blocks_.scales.begin() + first;
    auto bytes = blocks_.weights.begin() + first * af4s::weight_bytes_per_block;
    panel.scales.insert(panel.scales.end(), scales, scales + column_blocks);
    panel.weights.insert(panel.weights.end(), bytes, bytes + column_blocks * af4s::weight_bytes_per_block);
  }
  auto words = layout::pack_mxfp4_b_metadata(panel, {n, k});
  return {k, n, std::move(panel.weights), layout::metadata_to_le_bytes(words)};
}

} // namespace aigpu::quant

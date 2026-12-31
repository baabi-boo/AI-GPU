// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fp4_sparse/af4s.hpp"
#include "quantize.hpp"

#include <vector>

namespace aigpu::quant {

struct StockPanel {
  size_t logical_k;
  size_t columns;
  af4s::Bytes weights;
  af4s::Bytes metadata;
};

/// Host-only owning matrix. AF4S frames themselves carry no matrix dimensions.
class WeightMatrix {
public:
  /// B is K by N. Blocks always run down columns in increasing K.
  static WeightMatrix from_float(Matrix<const float> matrix, Statistics* statistics = nullptr);

  /// All frames except the last must be full. Throws on malformed numeric planes.
  static WeightMatrix from_frames(size_t k, size_t n, const std::vector<af4s::Bytes>& frames);

  /// Return non-owning quantized planes in column-major MXFP4 block order.
  Input planes() const &;
  Input planes() const && = delete;

  std::vector<af4s::EncodedFrame> compress() const;

  /// Extract one aligned, stock-compatible B panel for an eight-column tile group.
  StockPanel stock_panel(size_t first_k, size_t first_col, size_t k, size_t n) const;

  size_t depth() const {
    return shape_.rows;
  }

  size_t columns() const {
    return shape_.cols;
  }

private:
  explicit WeightMatrix(Shape shape);

  Shape shape_;
  Capacity capacity_{};
  af4s::Planes blocks_;
};

} // namespace aigpu::quant

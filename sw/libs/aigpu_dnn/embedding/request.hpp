// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../summary.hpp"
#include "../../aigpu_quant/delayed/recipe.hpp"

namespace aigpu::dnn::embedding {

using Configuration = aigpu_emb_shape;
using Counts = aigpu_emb_summary;
using Sizes = aigpu_emb_sizes;
using Arrays = aigpu_emb_arrays;

inline constexpr uint32_t missing = UINT32_MAX;

/// A table can be represented by its original physical rows or by a
/// compact copy of just the indexed rows. Only complete row-oriented
/// encodings retain their block multipliers through compaction.
struct alignas(8) Request {
  Configuration config{};

  bool has(uint32_t flag) const {
    return (config.flags & flag) != 0;
  }

  bool lookup() const {
    return config.mode == AIGPU_EMB_LOOKUP;
  }

  bool weighted() const {
    return has(AIGPU_EMB_WEIGHTED);
  }

  bool compact_gradient() const {
    return has(AIGPU_EMB_SPARSE);
  }

  bool clipping() const {
    return has(AIGPU_EMB_RENORM);
  }

  bool needs_upstream() const {
    return has(AIGPU_EMB_TABLE_GRAD | AIGPU_EMB_SAMPLE_GRAD);
  }

  bool needs_source() const {
    return config.mode == AIGPU_EMB_MAX && has(AIGPU_EMB_SOURCE | AIGPU_EMB_TABLE_GRAD);
  }

  bool padding(size_t row) const {
    return has(AIGPU_EMB_PADDING) && row == config.padding;
  }

  size_t output_rows() const {
    return lookup() ? config.tokens : config.bags;
  }

  size_t capacity() const {
    return kernels::minimum(config.rows, config.tokens);
  }

  size_t gradient_rows() const {
    return compact_gradient() ? capacity() : config.rows;
  }

  size_t output_cells() const {
    return output_rows() * config.width;
  }

  size_t derivative_cells() const {
    return gradient_rows() * config.width;
  }

  size_t update_cells() const {
    return capacity() * config.width;
  }

  bool compact_table() const {
    return !has(AIGPU_EMB_COLUMNS) && capacity() < config.rows;
  }

  size_t physical_rows() const {
    return !config.tokens || compact_table() ? capacity() : config.rows;
  }

  size_t offset_count() const {
    return lookup() ? 0 : size_t(config.bags) + 1;
  }

  Status table_shape(bool resident, quant::Shape& result) const {
    quant::Specification spec;
    if (has(AIGPU_EMB_PACKED)) {
      Status status = quant::delayed::describe(config.format, spec);
      if (status != Status::ok) {
        return status;
      }
      if (!quant::delayed::safe_bounds(spec).contains(config.multiplier)) {
        return Status::invalid_argument;
      }
      spec.tensor_scale = config.multiplier;
    } else if (config.format || config.multiplier || has(AIGPU_EMB_COLUMNS)) {
      return Status::invalid_argument;
    }
    size_t rows = resident ? physical_rows() : config.rows;
    if (!rows || !config.width) {
      return Status::invalid_shape;
    }
    Layout layout = has(AIGPU_EMB_COLUMNS) ? Layout::column_major : Layout::row_major;
    result = {rows, config.width, layout, spec};
    return Status::ok;
  }

  Status check() const {
    constexpr uint32_t supported = AIGPU_EMB_PADDING | AIGPU_EMB_WEIGHTED | AIGPU_EMB_FREQUENCY
                                 | AIGPU_EMB_TABLE_GRAD | AIGPU_EMB_SAMPLE_GRAD | AIGPU_EMB_SPARSE
                                 | AIGPU_EMB_RENORM | AIGPU_EMB_PACKED | AIGPU_EMB_COLUMNS
                                 | AIGPU_EMB_SOURCE;
    if ((config.flags & ~supported) || config.mode > AIGPU_EMB_MAX) {
      return Status::unsupported;
    }
    if (!config.rows || !config.width || (lookup() != (config.bags == 0))) {
      return Status::invalid_shape;
    }
    if (has(AIGPU_EMB_PADDING) ? config.padding >= config.rows : config.padding != 0) {
      return Status::invalid_argument;
    }
    if ((weighted() && config.mode != AIGPU_EMB_SUM)
        || (has(AIGPU_EMB_SAMPLE_GRAD) && !weighted())
        || (has(AIGPU_EMB_SPARSE | AIGPU_EMB_FREQUENCY) && !has(AIGPU_EMB_TABLE_GRAD))
        || (has(AIGPU_EMB_SOURCE) && config.mode != AIGPU_EMB_MAX)) {
      return Status::invalid_argument;
    }
    if (!kernels::finite(config.multiplier) || !kernels::finite(config.max_norm)
        || !kernels::finite(config.epsilon) || __builtin_isnan(config.order)) {
      return Status::nonfinite;
    }
    if (clipping()) {
      if (config.max_norm <= 0 || config.order < 1 || config.epsilon < 0) {
        return Status::invalid_argument;
      }
    } else if (config.max_norm || config.order || config.epsilon) {
      return Status::invalid_argument;
    }
    size_t limit = PTRDIFF_MAX / sizeof(float);
    if (output_rows() > limit / config.width || capacity() > limit / config.width
        || (has(AIGPU_EMB_TABLE_GRAD) && gradient_rows() > limit / config.width)
        || (!lookup() && config.bags >= limit)) {
      return Status::overflow;
    }
    quant::Shape shape;
    Status status = table_shape(false, shape);
    quant::Capacity bytes;
    if (status == Status::ok) {
      status = quant::storage_for(shape, bytes);
    }
    if (status != Status::ok) {
      return status;
    }
    return bytes.data_bytes > PTRDIFF_MAX || bytes.scale_bytes > PTRDIFF_MAX
         ? Status::overflow : Status::ok;
  }
};

template <typename T>
inline Status storage(Buffer buffer, size_t count) {
  if (!count) {
    return buffer.check(0);
  }
  return records<T>(buffer, count);
}

inline Status matrix(const Tensor& tensor, size_t rows, size_t cols, Access access) {
  if (!rows) {
    return tensor.absent() ? Status::ok : Status::invalid_argument;
  }
  Status status = require_shape(tensor, rows, cols, access);
  if (status != Status::ok) {
    return status;
  }
  if (access == Access::writable && tensor.layout != Layout::row_major) {
    return Status::invalid_layout;
  }
  return Status::ok;
}

inline Status fp32_matrix(const Tensor& tensor, size_t rows, size_t cols, Access access) {
  Status status = matrix(tensor, rows, cols, access);
  if (status != Status::ok || !rows) {
    return status;
  }
  return tensor.format == quant::Format::f32 && tensor.tensor_scale == 1
       ? Status::ok : Status::unsupported;
}

static_assert(sizeof(Request) == 48 && sizeof(Counts) == 32);
static_assert(sizeof(Sizes) == 96 && sizeof(Arrays) == 13 * sizeof(void*));

} // namespace aigpu::dnn::embedding

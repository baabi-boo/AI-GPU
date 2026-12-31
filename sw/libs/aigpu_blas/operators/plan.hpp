// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"
#include "../arena.hpp"

namespace aigpu::blas::operators {

/// External plane indices are independent of whether adjacent operands
/// are present. Compact physical indices are assigned only to live planes.
enum Plane : size_t {
  upstream = AIGPU_ARG_COUNT,
  result,
  derivatives,
  saved = derivatives + AIGPU_ARG_COUNT,
  projected,
  d_projected,
  d_product,
  d_preactivation,
  d_row,
  d_column,
  d_affine,
  plane_count
};

constexpr size_t derivative(size_t operand) {
  return operand < AIGPU_ARG_COUNT ? derivatives + operand : plane_count;
}

constexpr bool source(size_t index) {
  return index <= upstream;
}

constexpr bool destination(size_t index) {
  return index >= result && index < saved;
}

struct Binding {
  aigpu_op_arrays arrays{};

  const float* input(size_t index) const {
    if (index < AIGPU_ARG_COUNT) {
      return arrays.inputs[index];
    }
    return index == upstream ? arrays.upstream : nullptr;
  }

  float* output(size_t index) const {
    if (index >= derivatives && index < saved) {
      return arrays.derivatives[index - derivatives];
    }
    return index == result ? arrays.result : nullptr;
  }

  const float* pointer(size_t index) const {
    return source(index) ? input(index) : output(index);
  }
};

/// Immutable storage layout shared by shape queries, host evaluation
/// and device execution. Only successful shape queries update a plan.
class Plan {
public:
  static Status build(const aigpu_op_shape& shape, Plan& output) {
    Plan next;
    next.contract_ = {shape};
    Status status = next.contract_.check();
    if (status != Status::ok) {
      return status;
    }
    status = next.external();
    if (status != Status::ok) {
      return status;
    }
    status = next.scratch();
    if (status != Status::ok) {
      return status;
    }
    status = next.finish();
    if (status == Status::ok) {
      output = next;
    }
    return status;
  }

  Contract contract() const {
    return contract_;
  }

  aigpu_op_sizes sizes() const {
    return sizes_;
  }

  Span<const quant::Shape> shapes() const & {
    return {shapes_, count_};
  }

  Span<const quant::Shape> shapes() const && = delete;

  bool has(size_t index) const {
    return index < plane_count && elements_[index] != 0;
  }

  size_t slot(size_t index) const {
    return has(index) ? indices_[index] : SIZE_MAX;
  }

  size_t elements(size_t index) const {
    return has(index) ? elements_[index] : 0;
  }

  size_t records() const {
    return records_;
  }

  template <typename T>
  Matrix<T> view(size_t index, T* data) const {
    if (!has(index)) {
      return {};
    }
    const auto& shape = shapes_[indices_[index]];
    return kernels::contiguous<T>({data, elements_[index]}, shape.rows, shape.cols);
  }

  Status check(const Binding& bound) const {
    if (!sizes_.device_bytes) {
      return Status::invalid_argument;
    }
    Region data[saved]{};
    for (size_t i = 0; i < saved; ++i) {
      auto address = bound.pointer(i);
      if (!has(i)) {
        if (address) {
          return Status::invalid_argument;
        }
        continue;
      }
      auto matrix = view(i, address);
      Status status = matrix.check();
      if (status != Status::ok) {
        return status;
      }
      data[i] = matrix.region();
      if (destination(i)) {
        for (size_t j = 0; j < i; ++j) {
          if (data[i].overlaps(data[j])) {
            return Status::overlap;
          }
        }
      }
    }
    return Status::ok;
  }

private:
  Contract contract_;
  aigpu_op_sizes sizes_{};
  size_t count_ = 0;
  size_t records_ = 0;
  size_t indices_[plane_count]{};
  size_t elements_[plane_count]{};
  quant::Shape shapes_[plane_count]{};

  Status append(size_t plane, quant::Shape geometry) {
    if (plane >= plane_count || has(plane) || count_ >= plane_count) {
      return Status::incomplete;
    }
    size_t count;
    if (!kernels::checked_mul(geometry.rows, geometry.cols, count)
        || count > PTRDIFF_MAX / sizeof(float)) {
      return Status::overflow;
    }
    if (!count) {
      return Status::invalid_shape;
    }
    elements_[plane] = count;
    indices_[plane] = count_;
    shapes_[count_++] = geometry;
    return Status::ok;
  }

  Status external() {
    const auto& shape = contract_.shape;
    auto output = Contract::matrix(shape.rows, shape.cols);
    for (size_t i = 0; i < saved; ++i) {
      quant::Shape geometry;
      if (i < AIGPU_ARG_COUNT) {
        if (!contract_.provided(i)) {
          continue;
        }
        geometry = contract_.geometry(i);
      } else if (i >= derivatives) {
        if (!contract_.requested(i - derivatives)) {
          continue;
        }
        geometry = contract_.geometry(i - derivatives);
      } else if (i == upstream && !contract_.reverse()) {
        continue;
      } else {
        geometry = output;
      }
      Status status = append(i, geometry);
      if (status != Status::ok) {
        return status;
      }
      if (i < AIGPU_ARG_COUNT) {
        sizes_.elements[i] = elements_[i];
      }
    }
    sizes_.result_elements = elements_[result];
    size_t bytes;
    Status status = device::Arena::required(shapes(), bytes);
    if (status == Status::ok) {
      sizes_.external_bytes = bytes;
    }
    return status;
  }

  Status scratch() {
    const auto& shape = contract_.shape;
    auto matrix = Contract::matrix(shape.rows, shape.cols);
    auto low_rank = Contract::matrix(shape.rows, shape.rank);
    Status status = Status::ok;
    auto reserve = [&](bool needed, size_t slot, quant::Shape geometry) {
      if (status == Status::ok && needed) {
        status = append(slot, geometry);
      }
    };
    reserve(shape.rank, projected, low_rank);
    if (!contract_.reverse()) {
      return status;
    }
    bool dx = contract_.requested(AIGPU_ARG_X);
    bool gate_or_residual = (shape.gradients & mixture) != 0;
    bool affine = (shape.gradients & (row_parameters | column_parameters)) != 0;
    if (contract_.linear_map() || contract_.pointwise()) {
      reserve(contract_.linear_map(), saved, matrix);
      reserve(contract_.linear_map() || !dx, d_product, matrix);
      reserve(shape.rank && (dx || contract_.requested(AIGPU_ARG_DOWN)), d_projected, low_rank);
      reserve(affine, d_preactivation, matrix);
      reserve(contract_.requested(AIGPU_ARG_GAIN) && !contract_.requested(AIGPU_ARG_BIAS),
              d_column, Contract::matrix(1, shape.cols));
      reserve(contract_.requested(AIGPU_ARG_ROW_GAIN) && !contract_.requested(AIGPU_ARG_ROW_BIAS),
              d_row, Contract::matrix(shape.rows, 1));
    } else if (contract_.normalize()) {
      reserve(!dx && gate_or_residual, d_product, matrix);
      reserve(affine && !contract_.requested(AIGPU_ARG_GAIN),
              d_column, Contract::matrix(1, shape.cols));
    } else {
      reserve(!dx, d_product, matrix);
      reserve(contract_.requested(AIGPU_ARG_BIAS) && !contract_.requested(AIGPU_ARG_SCORE_BIAS),
              d_affine, matrix);
    }
    return status;
  }

  Status finish() {
    const auto& shape = contract_.shape;
    size_t record_bytes = 0;
    if (contract_.reverse() && contract_.normalize()) {
      if (!kernels::checked_mul(shape.rows, shape.groups, records_)
          || !kernels::checked_mul(records_, sizeof(dnn::NormRecord), record_bytes)) {
        return Status::overflow;
      }
    } else if (contract_.reverse() && contract_.softmax()) {
      records_ = shape.rows;
      if (!kernels::checked_mul(records_, sizeof(dnn::SoftmaxRecord), record_bytes)) {
        return Status::overflow;
      }
    }
    size_t arena;
    Status status = device::Arena::required(shapes(), arena);
    if (status != Status::ok) {
      return status;
    }
    size_t total;
    if (!kernels::checked_add(arena, record_bytes, total) || total > PTRDIFF_MAX) {
      return Status::overflow;
    }
    sizes_.temporary_bytes = arena - sizes_.external_bytes;
    sizes_.record_bytes = record_bytes;
    sizes_.device_bytes = total;
    return Status::ok;
  }
};

} // namespace aigpu::blas::operators

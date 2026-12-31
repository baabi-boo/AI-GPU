// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../layer.hpp"
#include "../../aigpu_dnn/normalize.hpp"
#include "../../aigpu_dnn/softmax.hpp"

#include <initializer_list>

namespace aigpu::blas::operators {

using kernels::Buffer;
using kernels::Layout;
using kernels::Matrix;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Tensor;

static_assert(sizeof(aigpu_op_shape) == 80 && offsetof(aigpu_op_shape, alpha) == 48);
static_assert(sizeof(aigpu_op_sizes) == 128 && offsetof(aigpu_op_sizes, device_bytes) == 120);
static_assert(sizeof(aigpu_op_arrays) == 24 * sizeof(void*));
static_assert(AIGPU_OP_LOG_SOFTMAX == 5 && AIGPU_ARG_COUNT == 11);

constexpr uint32_t bit(size_t index) {
  return index < AIGPU_ARG_COUNT ? uint32_t{1} << index : 0;
}

constexpr uint32_t column_parameters = bit(AIGPU_ARG_GAIN) | bit(AIGPU_ARG_BIAS);
constexpr uint32_t row_parameters = bit(AIGPU_ARG_ROW_GAIN) | bit(AIGPU_ARG_ROW_BIAS);
constexpr uint32_t mixture = bit(AIGPU_ARG_GATE) | bit(AIGPU_ARG_RESIDUAL);
constexpr uint32_t adapters = bit(AIGPU_ARG_UP) | bit(AIGPU_ARG_DOWN);
constexpr uint32_t scores = bit(AIGPU_ARG_SCORE_BIAS) | bit(AIGPU_ARG_BIAS);

/// Use an explicit table so a C++ activation extension cannot renumber
/// the stable C interface or accidentally become a supported function.
inline Status activation(const aigpu_op_shape& shape, dnn::Function& output) {
  using dnn::Activation;
  constexpr Activation supported[] = {
    Activation::identity, Activation::relu, Activation::clamp, Activation::leaky_relu,
    Activation::elu, Activation::sigmoid, Activation::tanh, Activation::softplus,
    Activation::silu, Activation::gelu, Activation::gelu_tanh, Activation::hard_swish,
    Activation::mish, Activation::squared_relu
  };
  constexpr size_t count = sizeof(supported) / sizeof(*supported);
  static_assert(count == AIGPU_ACT_SQUARED_RELU + 1);
  if (shape.activation >= count) {
    return Status::unsupported;
  }
  dnn::Function function{supported[shape.activation], {}, shape.first, shape.second};
  Status status = function.check();
  if (status == Status::ok) {
    output = function;
  }
  return status;
}

/// All mode-specific restrictions are checked before resolving a shape
/// into byte counts or touching any caller-owned storage.
struct Contract {
  aigpu_op_shape shape{};

  bool linear_map() const {
    return shape.operation == AIGPU_OP_LINEAR;
  }

  bool pointwise() const {
    return shape.operation == AIGPU_OP_POINTWISE;
  }

  bool normalize() const {
    return shape.operation == AIGPU_OP_LAYER_NORM || shape.operation == AIGPU_OP_RMS_NORM;
  }

  bool softmax() const {
    return shape.operation == AIGPU_OP_SOFTMAX || shape.operation == AIGPU_OP_LOG_SOFTMAX;
  }

  bool reverse() const {
    return shape.gradients != 0;
  }

  bool requested(size_t operand) const {
    return (shape.gradients & bit(operand)) != 0;
  }

  bool provided(size_t operand) const {
    return (bit(operand) & (required() | shape.optional)) != 0;
  }

  uint32_t required() const {
    uint32_t mask = bit(AIGPU_ARG_X);
    if (linear_map()) {
      mask |= bit(AIGPU_ARG_WEIGHT);
      if (shape.rank) {
        mask |= adapters;
      }
    }
    return mask;
  }

  uint32_t allowed() const {
    if (linear_map() || pointwise()) {
      return column_parameters | row_parameters | mixture;
    }
    if (normalize()) {
      return column_parameters | mixture;
    }
    return softmax() ? scores : 0;
  }

  Status check() const {
    if (!shape.rows || !shape.cols) {
      return Status::invalid_shape;
    }
    if (shape.operation > AIGPU_OP_LOG_SOFTMAX) {
      return Status::unsupported;
    }
    if (shape.reserved || shape.reserved_tail || (shape.optional & ~allowed())
        || (shape.gradients & ~(required() | shape.optional))) {
      return Status::invalid_argument;
    }
    for (float value : {shape.alpha, shape.beta, shape.adapter, shape.first, shape.second,
                        shape.epsilon, shape.cap}) {
      if (!kernels::finite(value)) {
        return Status::nonfinite;
      }
    }
    if ((shape.beta != 0) != provided(AIGPU_ARG_RESIDUAL)) {
      return Status::invalid_argument;
    }
    if (linear_map()) {
      if (!shape.depth || ((shape.adapter != 0) != (shape.rank != 0))) {
        return Status::invalid_shape;
      }
      if (shape.arithmetic > AIGPU_DOT_FP64) {
        return Status::unsupported;
      }
    } else if (shape.depth || shape.rank || shape.adapter || shape.arithmetic) {
      return Status::invalid_argument;
    }
    if (normalize()) {
      if (!shape.groups || shape.groups > shape.cols || shape.epsilon <= 0
          || shape.unit_offset > 1 || (shape.unit_offset && !provided(AIGPU_ARG_GAIN))) {
        return Status::invalid_argument;
      }
    } else if (shape.groups || shape.epsilon || shape.unit_offset) {
      return Status::invalid_argument;
    }
    if (softmax()) {
      if (shape.alpha <= 0 || shape.cap < 0) {
        return Status::invalid_argument;
      }
    } else if (shape.cap) {
      return Status::invalid_argument;
    }
    if (linear_map() || pointwise()) {
      dnn::Function function;
      return activation(shape, function);
    }
    return shape.activation || shape.first || shape.second ? Status::invalid_argument : Status::ok;
  }

  quant::Shape geometry(size_t operand) const {
    if (!provided(operand)) {
      return {};
    }
    switch (operand) {
    case AIGPU_ARG_X:
      return matrix(shape.rows, linear_map() ? shape.depth : shape.cols);
    case AIGPU_ARG_WEIGHT:
      return matrix(shape.cols, shape.depth);
    case AIGPU_ARG_BIAS:
    case AIGPU_ARG_GAIN:
      return matrix(1, shape.cols);
    case AIGPU_ARG_ROW_BIAS:
    case AIGPU_ARG_ROW_GAIN:
      return matrix(shape.rows, 1);
    case AIGPU_ARG_DOWN:
      return matrix(shape.rank, shape.depth);
    case AIGPU_ARG_UP:
      return matrix(shape.cols, shape.rank);
    case AIGPU_ARG_GATE:
    case AIGPU_ARG_RESIDUAL:
    case AIGPU_ARG_SCORE_BIAS:
      return matrix(shape.rows, shape.cols);
    default:
      return {};
    }
  }

  static quant::Shape matrix(size_t rows, size_t columns) {
    return {rows, columns, Layout::row_major, {}};
  }
};

} // namespace aigpu::blas::operators

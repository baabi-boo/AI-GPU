// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "layer.hpp"

namespace aigpu::blas::linear {

/// Select leaf derivatives. An adapter or gate absent from the forward
/// layer contributes no slots. Shared intermediates are always FP32.
struct Training {
  quant::Specification storage;
  Layout layout = Layout::row_major;
  bool inputs = true;
  bool weights = true;
  bool adapters = true;
  bool gates = true;
  bool residuals = true;
  bool affine = true;
};

enum class Derivative : uint8_t {
  product,
  input,
  weight,
  up,
  projected,
  factor,
  gate,
  residual,
  preactivation,
  row_bias,
  row_gain,
  column_bias,
  column_gain,
  count
};

struct GradientSlot {
  Derivative field = Derivative::count;
  quant::Shape shape;
  quant::Capacity capacity;
  size_t offset = 0;
  bool temporary = false;
};

/// Compute the full dependency closure and exact storage of a reverse
/// pass. The plan retains no borrowed tensor addresses and can be reused
/// with a layer of the same shape and trainable parameters.
class GradientPlan {
public:
  static constexpr size_t capacity = static_cast<size_t>(Derivative::count);

  size_t size() const {
    return size_;
  }

  size_t bytes() const {
    return bytes_;
  }

  Span<const GradientSlot> slots() const {
    return {slots_, size_};
  }

  Status shapes(Span<quant::Shape> output) const {
    if (!size_) {
      return Status::invalid_argument;
    }
    Status status = output.check(size_);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < size_; ++i) {
      output[i] = slots_[i].shape;
    }
    return Status::ok;
  }

  Status index(Derivative field, size_t& output) const {
    for (size_t i = 0; i < size_; ++i) {
      if (slots_[i].field == field) {
        output = i;
        return Status::ok;
      }
    }
    return Status::invalid_argument;
  }

  static Status make(const Layer& layer, Training request, GradientPlan& output) {
    Status status = layer.check();
    if (status != Status::ok) {
      return status;
    }
    if (layer.main.saved.absent()) {
      return Status::invalid_argument;
    }
    if (!kernels::valid_layout(request.layout)) {
      return Status::invalid_layout;
    }
    status = request.storage.check();
    if (status != Status::ok) {
      return status;
    }
    GradientPlan plan;
    status = plan.build(layer, request);
    if (status == Status::ok) {
      output = plan;
    }
    return status;
  }

  /// Bind a single byte allocation, splitting each slot into tight
  /// value and metadata ranges. Offsets use 64-byte granularity.
  Status bind(const Layer& layer, const Tensor& upstream, Buffer allocation,
              Gradients& result) const {
    if (!size_) {
      return Status::invalid_argument;
    }
    Status status = allocation.check(bytes_);
    if (status != Status::ok) {
      return status;
    }
    Tensor outputs[capacity];
    for (size_t i = 0; i < size_; ++i) {
      const auto& slot = slots_[i];
      Buffer values;
      Buffer scales;
      status = allocation.subrange(slot.offset, slot.capacity.data_bytes, values);
      if (status != Status::ok) {
        return status;
      }
      if (slot.capacity.scale_bytes) {
        status = allocation.subrange(slot.offset + slot.capacity.data_bytes,
                                     slot.capacity.scale_bytes, scales);
        if (status != Status::ok) {
          return status;
        }
      }
      status = Tensor::bind(slot.shape, values, scales, Access::writable, outputs[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return bind_slots(layer, upstream, {outputs, size_}, result);
  }

  /// Independently pitched slots follow the same order as shapes().
  Status bind_slots(const Layer& layer, const Tensor& upstream, Span<const Tensor> supplied,
                    Gradients& result) const {
    if (!size_ || supplied.size != size_) {
      return Status::invalid_shape;
    }
    Status status = supplied.check(size_);
    if (status != Status::ok) {
      return status;
    }
    GradientPlan current;
    status = make(layer, request_, current);
    if (status != Status::ok) {
      return status;
    }
    if (current.size() != size_) {
      return Status::invalid_shape;
    }
    Gradients tensors;
    tensors.upstream = upstream;
    for (size_t i = 0; i < size_; ++i) {
      const Tensor& tensor = supplied[i];
      const auto& expected = slots_[i];
      if (current.slots_[i].field != expected.field
          || current.slots_[i].temporary != expected.temporary
          || current.slots_[i].shape.rows != expected.shape.rows
          || current.slots_[i].shape.cols != expected.shape.cols
          || expected.shape.rows != tensor.rows || expected.shape.cols != tensor.cols) {
        return Status::invalid_shape;
      }
      if (expected.shape.layout != tensor.layout
          || expected.shape.spec.format != tensor.format
          || expected.shape.spec.scaling != tensor.scaling
          || expected.shape.spec.tensor_scale != tensor.tensor_scale) {
        return Status::invalid_layout;
      }
      tensors.*fields_[static_cast<size_t>(expected.field)] = tensor;
    }
    status = layer.check_backward(tensors);
    if (status == Status::ok) {
      result = tensors;
    }
    return status;
  }

private:
  static constexpr Tensor Gradients::* fields_[] = {
      &Gradients::d_product, &Gradients::d_input, &Gradients::d_weight, &Gradients::d_up,
      &Gradients::d_projected, &Gradients::d_factor, &Gradients::d_gate, &Gradients::d_residual,
      &Gradients::d_preactivation, &Gradients::d_row_bias, &Gradients::d_row_gain,
      &Gradients::d_column_bias, &Gradients::d_column_gain};
  static_assert(sizeof(fields_) / sizeof(fields_[0]) == capacity);

  Training request_;
  GradientSlot slots_[capacity]{};
  size_t bytes_ = 0;
  size_t size_ = 0;

  Status add(Derivative field, size_t rows, size_t cols, bool temporary) {
    if (size_ >= capacity) {
      return Status::overflow;
    }
    GradientSlot slot;
    slot.field = field;
    slot.shape = {rows, cols, request_.layout,
                  temporary ? quant::Specification{quant::Format::f32} : request_.storage};
    slot.temporary = temporary;
    Status status = quant::storage_for(slot.shape, slot.capacity);
    if (status != Status::ok) {
      return status;
    }
    size_t end;
    if (!kernels::checked_align(bytes_, 64, slot.offset)
        || !kernels::checked_add(slot.offset, slot.capacity.data_bytes, end)
        || !kernels::checked_add(end, slot.capacity.scale_bytes, end)
        || end > PTRDIFF_MAX) {
      return Status::overflow;
    }
    bytes_ = end;
    slots_[size_++] = slot;
    return Status::ok;
  }

  Status build(const Layer& layer, Training request) {
    request_ = request;
    const auto& op = layer.main;
    size_t m = op.output.rows;
    size_t n = op.output.cols;
    size_t k = op.left.cols();
    size_t rank = op.adapter.down.cols();
    Status status = add(Derivative::product, m, n, true);
    if (status != Status::ok) {
      return status;
    }
    auto need = [&](bool enabled, Derivative field, size_t rows, size_t cols,
                    bool temporary = false) {
      if (enabled && status == Status::ok) {
        status = add(field, rows, cols, temporary);
      }
    };
    need(request.inputs, Derivative::input, m, k);
    need(request.weights, Derivative::weight, k, n);
    if (layer.adapted()) {
      need(request.adapters, Derivative::up, rank, n);
      need(request.adapters || request.inputs, Derivative::projected, m, rank, true);
      need(request.adapters, Derivative::factor, k, rank);
    }
    const auto& epilogue = op.epilogue;
    need(request.gates && !epilogue.gate.absent(), Derivative::gate, m, n);
    need(request.residuals && !epilogue.residual.absent(), Derivative::residual, m, n);
    if (request.affine) {
      bool rows = !epilogue.rows.absent();
      bool cols = !epilogue.columns.absent();
      need(rows || cols, Derivative::preactivation, m, n, true);
      need(rows, Derivative::row_bias, m, 1, epilogue.rows.bias.absent());
      need(!epilogue.rows.gains.absent(), Derivative::row_gain, m, 1);
      need(cols, Derivative::column_bias, 1, n, epilogue.columns.bias.absent());
      need(!epilogue.columns.gains.absent(), Derivative::column_gain, 1, n);
    }
    return status;
  }
};

} // namespace aigpu::blas::linear

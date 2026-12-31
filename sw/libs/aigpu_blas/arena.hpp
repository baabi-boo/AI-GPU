// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "resident.hpp"
#include "../aigpu_quant/tensor.hpp"

namespace aigpu::blas::device {

using wmma::Context;
using wmma::Outcome;
using wmma::Stage;
using kernels::Buffer;
using kernels::Matrix;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Tensor;

/// One allocation per group of tensors. All slots are tight, independently
/// aligned and disjoint. Indices follow the original array of shapes.
class Arena {
public:
  Arena();
  Arena(Arena&&) noexcept;
  Arena& operator=(Arena&&) noexcept;
  ~Arena();

  /// Obtain the same byte requirement used by allocate, without device I/O.
  static Status required(Span<const quant::Shape> shapes, size_t& bytes);
  static Outcome allocate(Context context, Span<const quant::Shape> shapes, Arena& output);

  size_t size() const;
  size_t bytes() const;
  vx_device_h device() const;

  /// Out-of-range lookups fail and leave the descriptor unchanged.
  Status view(size_t index, Tensor& output, Access access = Access::input) const;
  Status shape(size_t index, quant::Shape& output) const;

  /// Copy verified canonical planes. Encoding a host matrix uses the
  /// requested slot's numeric format on the host.
  Outcome upload(Context context, size_t index, quant::Input source);
  Outcome encode(Context context, size_t index, Matrix<const float> source,
                 quant::Statistics* statistics = nullptr);

  Outcome download(Context context, size_t index, quant::Output destination) const;
  Outcome decode(Context context, size_t index, Matrix<float> destination) const;

  struct Readback {
    size_t index;
    Matrix<float> destination;
  };

  /// Validate every destination, stage all reads and check all codes before
  /// copying any results into caller-owned FP32 matrices.
  Outcome publish(Context context, Span<const Readback> requests) const;

private:
  struct Storage;
  std::unique_ptr<Storage> data_;
};

} // namespace aigpu::blas::device

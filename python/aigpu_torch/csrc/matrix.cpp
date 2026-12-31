// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"
#include "write.hpp"

#include <aigpu_blas/linear.hpp>
#include <ATen/MemoryOverlap.h>
#include <ATen/ops/addmm.h>
#include <ATen/ops/baddbmm.h>
#include <ATen/ops/bmm.h>
#include <ATen/ops/empty.h>
#include <ATen/ops/mm.h>
#include <torch/library.h>

#include <utility>

namespace aigpu::framework {
namespace {

using kernels::Status;
using blas::linear::Operand;
using blas::linear::Product;
using at::Scalar;

void require(Status status, const char* phase) {
  TORCH_CHECK(status == Status::ok, "aigpuBLAS ", phase, ": ", kernels::describe(status));
}

quant::Format format(at::ScalarType dtype) {
  switch (dtype) {
  case at::kFloat:
    return quant::Format::f32;
  case at::kHalf:
    return quant::Format::f16;
  case at::kBFloat16:
    return quant::Format::bf16;
  default:
    TORCH_CHECK(false, "unsupported matrix input ", dtype);
  }
}

kernels::Buffer buffer(const Tensor& matrix) {
  TORCH_INTERNAL_ASSERT(matrix.device().is_cpu() && matrix.is_contiguous());
  return {reinterpret_cast<uintptr_t>(matrix.data_ptr()), matrix.nbytes()};
}

tensor::Tensor descriptor(const Tensor& matrix, tensor::Access access = tensor::Access::input) {
  TORCH_INTERNAL_ASSERT(matrix.dim() == 2 && matrix.numel());
  tensor::Tensor result;
  quant::Shape shape{static_cast<size_t>(matrix.size(0)), static_cast<size_t>(matrix.size(1)),
                     kernels::Layout::row_major, {format(matrix.scalar_type())}};
  require(tensor::Tensor::bind(shape, buffer(matrix), {}, access, result), "matrix binding");
  return result;
}

class Dense {
public:
  explicit Dense(const Tensor& matrix) {
    // A linear layer presents the weight as W.T. Bind its original
    // row-major lines directly instead of packing a second matrix.
    if (matrix.stride(0) == 1 && matrix.stride(1) == matrix.size(0)) {
      bytes_ = matrix.t();
      view_ = descriptor(bytes_).transpose();
    } else {
      bytes_ = matrix.contiguous();
      view_ = descriptor(bytes_);
    }
  }

  const tensor::Tensor& view() const {
    return view_;
  }

private:
  Tensor bytes_;
  tensor::Tensor view_;
};

void matrix_args(const Tensor& left, const Tensor& right) {
  TORCH_CHECK(left.device().type() == kType && left.device() == right.device(),
              "expected both matrix arguments on one aigpu device");
  TORCH_CHECK(left.scalar_type() == right.scalar_type(), "matrix dtypes differ");
}

struct Geometry {
  int64_t batch;
  int64_t rows;
  int64_t cols;
  int64_t depth;
  bool batched;

  static Geometry check(const Tensor& x, const Tensor& y, bool batch) {
    matrix_args(x, y);
    const auto rank = batch ? 3 : 2;
    TORCH_CHECK(x.dim() == rank && y.dim() == rank, "expected rank ", rank, " matrices");
    TORCH_CHECK(!batch || x.size(0) == y.size(0), "batch dimensions differ");
    TORCH_CHECK(x.size(-1) == y.size(-2), "incompatible reduction dimensions ",
                x.size(-1), " and ", y.size(-2));
    return {batch ? x.size(0) : 1, x.size(-2), y.size(-1), x.size(-1), batch};
  }

  std::vector<int64_t> sizes() const {
    if (batched) {
      return {batch, rows, cols};
    }
    return {rows, cols};
  }

  bool empty_product() const {
    return !batch || !rows || !cols || !depth;
  }

  Tensor slice(const Tensor& x, int64_t index) const {
    return batched ? x.select(0, index) : x;
  }
};

Tensor cpu_product(const Geometry& shape, const Tensor& a, const Tensor& b, const Tensor& c,
                   const Scalar& beta, const Scalar& alpha) {
  if (c.defined()) {
    return shape.batched ? at::baddbmm(c, a, b, beta, alpha) : at::addmm(c, a, b, beta, alpha);
  }
  return shape.batched ? at::bmm(a, b) : at::mm(a, b);
}

void multiply(const Tensor& dst, const Tensor& left, const Tensor& right, const Tensor& add,
              float beta, float alpha) {
  Dense a(left);
  Dense b(right);
  // The tensor quantizer saturates on overflow. ATen expects the IEEE
  // conversion to half and bfloat16, so narrow from FP32 at the boundary.
  auto output = dst.scalar_type() == at::kFloat
      ? dst : at::empty(dst.sizes(), dst.options().dtype(at::kFloat));
  Product work;
  work.left = Operand::dense(a.view());
  work.right = Operand::dense(b.view());
  work.output = descriptor(output, tensor::Access::writable);
  work.epilogue.alpha = alpha;
  Tensor extra;
  if (add.defined() && beta != 0) {
    if (add.stride(0) == 0 && beta == 1) {
      extra = add.select(0, 0).to(at::kFloat).contiguous();
      work.epilogue.columns.bias = buffer(extra);
    } else {
      extra = add.contiguous();
      work.epilogue.residual = descriptor(extra);
      work.epilogue.beta = beta;
    }
  }
  tensor::Metrics metrics;
  require(work.check(), "product");
  require(work.run(1, 0, metrics), "compute");
  require(metrics.check(), "conversion");
  TORCH_CHECK(metrics.elements == static_cast<uint64_t>(output.numel()),
              "aigpuBLAS incomplete output");
  if (!output.is_same(dst)) {
    dst.copy_(output);
  }
}

Tensor contract(bool batch, const Tensor& left, const Tensor& right, const Tensor& add = {},
                const Scalar& beta = 0, const Scalar& alpha = 1) {
  auto shape = Geometry::check(left, right, batch);
  const auto sizes = shape.sizes();
  const DeviceIndex ordinal = left.device().index();
  Tensor c;
  if (add.defined()) {
    matrix_args(left, add);
    c = host_view(add).expand(sizes);
  }
  auto x = host_view(left);
  auto y = host_view(right);
  auto output = fresh(left, sizes);
  auto out = host_view(output);
  const auto dtype = left.scalar_type();
  if (shape.empty_product() || (dtype != at::kFloat && dtype != at::kHalf && dtype != at::kBFloat16)) {
    out.copy_(cpu_product(shape, x, y, c, beta, alpha));
    record("aten.matrix", ordinal);
    return output;
  }
  const float a = alpha.toFloat();
  const float b = beta.toFloat();
  TORCH_CHECK(kernels::finite(a) && kernels::finite(b), "expected finite matrix multipliers");
  for (int64_t i = 0; i < shape.batch; ++i) {
    Tensor residual = c.defined() ? shape.slice(c, i) : Tensor();
    multiply(shape.slice(out, i), shape.slice(x, i), shape.slice(y, i), residual, b, a);
  }
  record("blas.products", ordinal, shape.batch);
  record("blas.outputs", ordinal, output.numel());
  record(shape.batched ? "blas.bmm" : "blas.mm", ordinal);
  if (c.defined() && b != 0) {
    record("blas.epilogue", ordinal);
  }
  return output;
}

Tensor mm(const Tensor& a, const Tensor& b) {
  return contract(false, a, b);
}

Tensor bmm(const Tensor& a, const Tensor& b) {
  return contract(true, a, b);
}

Tensor addmm(const Tensor& c, const Tensor& a, const Tensor& b, const Scalar& beta, const Scalar& alpha) {
  return contract(false, a, b, c, beta, alpha);
}

Tensor baddbmm(const Tensor& c, const Tensor& a, const Tensor& b, const Scalar& beta, const Scalar& alpha) {
  return contract(true, a, b, c, beta, alpha);
}

Tensor mv(const Tensor& a, const Tensor& b) {
  TORCH_CHECK(b.dim() == 1, "mv requires a vector");
  return contract(false, a, b.unsqueeze(1)).squeeze(1);
}

Tensor addmv(const Tensor& c, const Tensor& a, const Tensor& b, const Scalar& beta, const Scalar& alpha) {
  TORCH_CHECK(b.dim() == 1 && c.dim() <= 1, "addmv requires a vector and scalar or vector bias");
  return contract(false, a, b.unsqueeze(1), c.unsqueeze(-1), beta, alpha).squeeze(1);
}

Tensor dot(const Tensor& a, const Tensor& b) {
  TORCH_CHECK(a.dim() == 1 && b.dim() == 1, "dot requires two vectors");
  return contract(false, a.unsqueeze(0), b.unsqueeze(1)).squeeze();
}

Tensor& write_matrix(Tensor& target, const Tensor& value, bool inplace) {
  matrix_args(value, target);
  check_distinct_elements(target);
  if (target.sizes() != value.sizes()) {
    TORCH_CHECK(!inplace, "in-place matrix update cannot resize the destination");
    target.resize_(value.sizes());
  }
  return copy_data(target, value, false);
}

Tensor& mm_out(const Tensor& a, const Tensor& b, Tensor& out) {
  return write_matrix(out, contract(false, a, b), false);
}

Tensor& bmm_out(const Tensor& a, const Tensor& b, Tensor& out) {
  return write_matrix(out, contract(true, a, b), false);
}

template <bool Batch>
Tensor& update(Tensor& c, const Tensor& a, const Tensor& b, const Scalar& beta, const Scalar& alpha) {
  return write_matrix(c, contract(Batch, a, b, c, beta, alpha), true);
}

template <bool Batch>
Tensor& update_out(const Tensor& c, const Tensor& a, const Tensor& b, const Scalar& beta,
                   const Scalar& alpha, Tensor& out) {
  return write_matrix(out, contract(Batch, a, b, c, beta, alpha), false);
}

} // namespace

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("mm", mm);
  module.impl("mm.out", mm_out);
  module.impl("bmm", bmm);
  module.impl("bmm.out", bmm_out);
  module.impl("addmm", addmm);
  module.impl("addmm_", update<false>);
  module.impl("addmm.out", update_out<false>);
  module.impl("baddbmm", baddbmm);
  module.impl("baddbmm_", update<true>);
  module.impl("baddbmm.out", update_out<true>);
  module.impl("mv", mv);
  module.impl("addmv", addmv);
  module.impl("dot", dot);
}

} // namespace aigpu::framework

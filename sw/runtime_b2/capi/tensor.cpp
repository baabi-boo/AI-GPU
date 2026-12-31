// SPDX-License-Identifier: Apache-2.0
#include "tensor.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuTensorContiguous(aigpuBuffer storage, size_t element_bytes,
                                  size_t rank, const size_t* shape, aigpuTensor* tensor) {
  return create<TensorView>(tensor, [&] {
    return TensorView::contiguous(*get<Buffer>(storage), element_bytes, axes(rank, shape));
  });
}

aigpuResult aigpuTensorStrided(aigpuBuffer storage, size_t element_bytes,
                               size_t rank, const size_t* shape, const ptrdiff_t* strides,
                               size_t origin, aigpuTensor* tensor) {
  return create<TensorView>(tensor, [&] {
    return TensorView::strided(*get<Buffer>(storage), element_bytes,
                               axes(rank, shape), axes(rank, strides), origin);
  });
}

aigpuResult aigpuTensorGetInfo(aigpuTensor tensor, aigpuTensorInfo* info) {
  return invoke([&] {
    auto view = get<TensorView>(tensor);
    aigpuTensorInfo result{};
    result.rank = view->rank();
    result.element_bytes = view->element_bytes();
    result.elements = view->elements();
    result.packed_bytes = view->packed_bytes();
    result.origin = view->origin();
    std::copy(view->shape().begin(), view->shape().end(), result.shape);
    std::copy(view->strides().begin(), view->strides().end(), result.strides);
    result.contiguous = view->contiguous();
    result.dense = view->dense();
    result.writable = view->writable();
    output(info) = result;
  });
}

aigpuResult aigpuTensorStorage(aigpuTensor tensor, aigpuBuffer* storage) {
  return create<Buffer>(storage, [&] {
    return get<TensorView>(tensor)->storage();
  });
}

aigpuResult aigpuTensorOffset(aigpuTensor tensor, size_t rank, const size_t* coordinates,
                              size_t* byte_offset) {
  return invoke([&] {
    output(byte_offset) = get<TensorView>(tensor)->offset(axes(rank, coordinates));
  });
}

aigpuResult aigpuTensorLinearOffset(aigpuTensor tensor, size_t index, size_t* byte_offset) {
  return invoke([&] {
    output(byte_offset) = get<TensorView>(tensor)->offset(index);
  });
}

aigpuResult aigpuTensorSlice(aigpuTensor source, size_t axis, size_t first, size_t count,
                             ptrdiff_t step, aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->slice(axis, first, count, step);
  });
}

aigpuResult aigpuTensorWindow(aigpuTensor source, size_t rank, const size_t* first,
                              const size_t* shape, aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->window(axes(rank, first), axes(rank, shape));
  });
}

aigpuResult aigpuTensorReverse(aigpuTensor source, size_t axis, aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->reverse(axis);
  });
}

aigpuResult aigpuTensorPermute(aigpuTensor source, size_t rank, const size_t* order,
                               aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->permute(axes(rank, order));
  });
}

aigpuResult aigpuTensorTranspose(aigpuTensor source, size_t a, size_t b, aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->transpose(a, b);
  });
}

aigpuResult aigpuTensorBroadcast(aigpuTensor source, size_t rank, const size_t* shape,
                                 aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->broadcast(axes(rank, shape));
  });
}

aigpuResult aigpuTensorReshape(aigpuTensor source, size_t rank, const size_t* shape,
                               aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->reshape(axes(rank, shape));
  });
}

aigpuResult aigpuTensorWindows(aigpuTensor source, size_t axis, size_t width, size_t step,
                               size_t dilation, aigpuTensor* result) {
  return create<TensorView>(result, [&] {
    return get<TensorView>(source)->windows(axis, width, step, dilation);
  });
}

aigpuResult aigpuTensorDescribeCopy(aigpuTensor destination, aigpuTensor source,
                                    aigpuTensorCopyInfo* info) {
  return invoke([&] {
    auto value = describe_copy(*get<TensorView>(destination), *get<TensorView>(source));
    output(info) = {value.logical_bytes, value.staging_bytes, value.blocks,
                    value.bytes_per_block, value.overlapping_storage, value.preserves_padding};
  });
}

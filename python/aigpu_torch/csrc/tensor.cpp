// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"
#include "write.hpp"

#include <ATen/EmptyTensor.h>
#include <ATen/MemoryOverlap.h>
#include <ATen/native/Resize.h>
#include <ATen/ops/_local_scalar_dense_native.h>
#include <ATen/ops/_reshape_alias_native.h>
#include <ATen/ops/as_strided_native.h>
#include <ATen/ops/empty_strided.h>
#include <ATen/ops/from_blob.h>
#include <ATen/ops/unfold_native.h>
#include <ATen/ops/view_native.h>
#include <c10/core/DeviceGuard.h>
#include <torch/library.h>

#include <algorithm>
#include <limits>
#include <utility>

namespace aigpu::framework {
namespace {

using at::IntArrayRef;
using at::MemoryFormat;
using c10::SymIntArrayRef;
using Format = std::optional<MemoryFormat>;

void validate_format(Format format, size_t dimensions) {
  TORCH_CHECK(!format || *format == MemoryFormat::Contiguous
                  || (*format == MemoryFormat::ChannelsLast && dimensions == 4)
                  || (*format == MemoryFormat::ChannelsLast3d && dimensions == 5),
              "aigpu requires contiguous or rank-compatible channels-last memory format");
}

at::ScalarType validate_options(std::optional<at::ScalarType> type,
                                std::optional<at::Layout> layout,
                                std::optional<bool> pin) {
  TORCH_CHECK(c10::layout_or_default(layout) == at::kStrided, "aigpu supports strided layout");
  TORCH_CHECK(!pin.value_or(false), "pin_memory requires a CPU allocation");
  const auto scalar = c10::dtype_or_default(type);
  TORCH_CHECK(c10::isFloatingType(scalar) || c10::isIntegralType(scalar, true),
              "unsupported aigpu scalar type ", scalar);
  return scalar;
}

Tensor allocate(IntArrayRef sizes, at::ScalarType type, Device device, Format format) {
  at::detail::check_size_nonnegative(sizes);
  validate_format(format, sizes.size());
  const c10::DeviceGuard guard(device);
  auto result = Tensor(at::detail::empty_generic(sizes, allocator(), c10::DispatchKeySet(kKey),
                                                type, format));
  record("storage.empty", device.index());
  return result;
}

Tensor empty(SymIntArrayRef shape, std::optional<at::ScalarType> dtype,
             std::optional<at::Layout> layout, std::optional<Device> target,
             std::optional<bool> pin, Format format) {
  const auto scalar = validate_options(dtype, layout, pin);
  return allocate(C10_AS_INTARRAYREF_SLOW(shape), scalar, resolve(target), format);
}

void strides_ok(IntArrayRef shape, IntArrayRef strides) {
  at::detail::check_size_nonnegative(shape);
  TORCH_CHECK(shape.size() == strides.size(), "tensor shape and stride ranks differ");
  for (auto value : strides) {
    TORCH_CHECK(value >= 0, "negative strides are unsupported");
  }
}

Tensor empty_strided(SymIntArrayRef shape, SymIntArrayRef stride,
                     std::optional<at::ScalarType> dtype, std::optional<at::Layout> layout,
                     std::optional<Device> target, std::optional<bool> pin) {
  const auto scalar = validate_options(dtype, layout, pin);
  const Device device = resolve(target);
  auto sizes = C10_AS_INTARRAYREF_SLOW(shape);
  auto strides = C10_AS_INTARRAYREF_SLOW(stride);
  strides_ok(sizes, strides);
  const c10::DeviceGuard guard(device);
  auto result = Tensor(at::detail::empty_strided_generic(sizes, strides, allocator(),
                                                        c10::DispatchKeySet(kKey), scalar));
  record("storage.empty_strided", device.index());
  return result;
}

const Tensor& resize_tensor(const Tensor& tensor, SymIntArrayRef shape, Format format) {
  const auto sizes = C10_AS_INTARRAYREF_SLOW(shape);
  at::detail::check_size_nonnegative(sizes);
  validate_format(format, sizes.size());
  const auto& storage = tensor.storage();
  auto* impl = tensor.unsafeGetTensorImpl();
  const bool changed = sizes != tensor.sizes();
  TORCH_CHECK(impl->allow_tensor_metadata_change(), "tensor metadata is immutable");
  if (changed || format) {
    const size_t bytes = at::detail::computeStorageNbytesContiguous(
        sizes, tensor.element_size(), tensor.storage_offset());
    if (bytes > storage.nbytes()) {
      resize_storage(storage, bytes);
    }
  }
  if (changed) {
    impl->set_sizes_contiguous(sizes);
  }
  if (format) {
    impl->empty_tensor_restride(*format);
  }
  record("storage.resize", tensor.device().index());
  return tensor;
}

Tensor& bind_storage(Tensor& target, at::Storage storage, c10::SymInt offset,
                     SymIntArrayRef shape, SymIntArrayRef stride) {
  const int64_t start = offset.expect_int();
  TORCH_CHECK(start >= 0, "negative storage offset");
  const auto sizes = C10_AS_INTARRAYREF_SLOW(shape);
  const auto strides = C10_AS_INTARRAYREF_SLOW(stride);
  const bool contiguous = strides.empty();
  TORCH_CHECK(storage && storage.device() == target.device(), "set_ requires a matching device");
  TORCH_CHECK(storage.allocator() == allocator(), "set_ requires storage from the aigpu pool");
  TORCH_CHECK(target.unsafeGetTensorImpl()->allow_tensor_metadata_change(), "tensor metadata is immutable");
  at::detail::check_size_nonnegative(sizes);
  if (!contiguous) {
    strides_ok(sizes, strides);
  }
  const size_t bytes = contiguous
      ? at::detail::computeStorageNbytesContiguous(sizes, target.element_size(), start)
      : at::detail::computeStorageNbytes(sizes, strides, target.element_size(), start);
  if (bytes > storage.nbytes()) {
    resize_storage(storage, bytes);
  }
  auto* impl = target.unsafeGetTensorImpl();
  impl->set_storage_keep_dtype(std::move(storage));
  if (contiguous) {
    impl->set_sizes_contiguous(sizes);
    impl->set_storage_offset(start);
  } else {
    impl->set_sizes_and_strides(sizes, strides, start);
  }
  return target;
}

Tensor& bind_all(Tensor& target, at::Storage storage) {
  TORCH_CHECK(storage, "invalid storage");
  auto n = storage.nbytes() / target.element_size();
  TORCH_CHECK(n <= static_cast<size_t>(std::numeric_limits<int64_t>::max()), "too many elements");
  return bind_storage(target, std::move(storage), 0, {static_cast<int64_t>(n)}, {});
}

Tensor& bind_tensor(Tensor& target, const Tensor& source) {
  TORCH_CHECK(target.scalar_type() == source.scalar_type(), "set_ requires a matching scalar type");
  validate_storage(source);
  return bind_storage(target, source.storage(), source.sym_storage_offset(), source.sym_sizes(),
                      source.sym_strides());
}

Tensor& clear(Tensor& target) {
  auto block = allocate({0}, target.scalar_type(), target.device(), std::nullopt);
  return bind_tensor(target, block);
}

Tensor from(const Tensor& source, const Tensor& destination, bool non_blocking) {
  auto out = destination;
  return copy_data(out, source, non_blocking);
}

Tensor from_and_resize(const Tensor& source, const Tensor& destination) {
  if (source.sizes() != destination.sizes()) {
    destination.resize_(source.sizes());
  }
  return from(source, destination, false);
}

Tensor& fill_scalar(Tensor& target, const at::Scalar& value) {
  host_view(target).fill_(value);
  record("host.fill", target.device().index());
  return target;
}

Tensor& fill_tensor(Tensor& target, const Tensor& value) {
  TORCH_CHECK(value.dim() == 0, "expected a scalar fill value");
  TORCH_CHECK(value.device().is_cpu() || value.device() == target.device(),
              "fill value belongs to another device");
  return fill_scalar(target, value.item());
}

Tensor& zero(Tensor& target) {
  return fill_scalar(target, at::Scalar(0));
}

at::Scalar scalar_value(const Tensor& tensor) {
  TORCH_CHECK(tensor.numel() == 1, "expected a single element");
  record("host.scalar", tensor.device().index());
  return at::native::_local_scalar_dense_cpu(host_view(tensor));
}

Tensor reshape_alias(const Tensor& tensor, IntArrayRef sizes, IntArrayRef strides) {
  strides_ok(sizes, strides);
  at::native::checkInBoundsForStorage(sizes, strides, tensor.storage_offset(),
                                      tensor.dtype(), tensor.storage());
  return at::native::_reshape_alias(tensor, sizes, strides);
}

} // namespace

Tensor fresh(const Tensor& like, IntArrayRef sizes, std::optional<at::ScalarType> type) {
  const auto scalar = validate_options(type.value_or(like.scalar_type()), std::nullopt, false);
  return allocate(sizes, scalar, resolve(like.device()), MemoryFormat::Contiguous);
}

Tensor host_view(const Tensor& tensor) {
  validate_storage(tensor);
  TORCH_CHECK(!tensor.is_conj() && !tensor.is_neg(), "materialize lazy view flags before host access");
  auto options = at::TensorOptions().dtype(tensor.scalar_type()).device(at::kCPU);
  if (tensor.numel() == 0) {
    return at::empty_strided(tensor.sizes(), tensor.strides(), options);
  }
  // Keep the owner alive and use the address of the first logical
  // element, even for a slice with a nonzero storage offset. Host aliases
  // remain inside synchronous kernels, never escaping to the caller.
  return at::from_blob(tensor.data_ptr(), tensor.sizes(), tensor.strides(),
                       [keep = tensor.storage()](void*) { (void)keep; }, options);
}

Tensor& copy_data(Tensor& to, const Tensor& from, bool non_blocking) {
  const bool local_out = to.device().type() == kType;
  const bool local_in = from.device().type() == kType;
  TORCH_CHECK((local_out || to.device().is_cpu()) && (local_in || from.device().is_cpu())
                  && (local_out || local_in),
              "copy requires CPU or aigpu endpoints");
  if (to.is_same(from)) {
    return to;
  }
  at::assert_no_partial_overlap(to, from);
  check_distinct_elements(to);
  Tensor output = local_out ? host_view(to) : to;
  Tensor input = local_in ? host_view(from) : from;
  if (local_in && local_out && to.storage().is_alias_of(from.storage())) {
    // Host views are distinct temporary TensorImpls. Copying through
    // them must never lose the original storage overlap information.
    if (to.data_ptr() == from.data_ptr() && to.sizes() == from.sizes()
        && to.strides() == from.strides() && to.scalar_type() == from.scalar_type()) {
      return to;
    }
    input = input.clone();
  }
  output.copy_(input, false);
  const auto device = local_out ? to.device().index() : from.device().index();
  const char* transfer = local_out ? (local_in ? "copy.local_bytes" : "copy.upload_bytes")
                                   : "copy.download_bytes";
  record(transfer, device, static_cast<int64_t>(to.nbytes()));
  if (non_blocking) {
    record("copy.synchronous_hint", device);
  }
  return to;
}

TORCH_LIBRARY_IMPL(aten, PrivateUse1, module) {
  module.impl("empty.memory_format", empty);
  module.impl("empty_strided", empty_strided);
  module.impl("resize_", resize_tensor);
  module.impl("set_", clear);
  module.impl("set_.source_Storage", bind_all);
  module.impl("set_.source_Storage_storage_offset", bind_storage);
  module.impl("set_.source_Tensor", bind_tensor);
  module.impl("view", at::native::view);
  module.impl("as_strided", at::native::as_strided_tensorimpl);
  module.impl("_reshape_alias", reshape_alias);
  module.impl("unfold", at::native::unfold);
  module.impl("copy_", copy_data);
  module.impl("_copy_from", from);
  module.impl("_copy_from_and_resize", from_and_resize);
  module.impl("zero_", zero);
  module.impl("fill_.Scalar", fill_scalar);
  module.impl("fill_.Tensor", fill_tensor);
  module.impl("_local_scalar_dense", scalar_value);
}

} // namespace aigpu::framework

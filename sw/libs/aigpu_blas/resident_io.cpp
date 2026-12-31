// SPDX-License-Identifier: Apache-2.0
#include "resident_io.hpp"

#include <algorithm>

namespace aigpu::blas::wmma::detail {
namespace {

Outcome complete(vx_result_t submitted, vx_event_h event, Stage stage) {
  if (submitted != VX_SUCCESS) {
    return native(submitted, stage);
  }
  vx_result_t waited = vx_event_wait_value(event, 1, VX_TIMEOUT_INFINITE);
  vx_result_t released = vx_event_release(event);
  return native(waited == VX_SUCCESS ? released : waited, stage);
}

Status validate_range(Buffer buffer, size_t offset, const void* data, size_t bytes) {
  if (bytes == 0) {
    return Status::ok;
  }
  if (!data || !buffer.address || offset > buffer.bytes || bytes > buffer.bytes - offset) {
    return Status::insufficient_storage;
  }
  return Status::ok;
}

} // namespace

Outcome capabilities(Context context) {
  if (!context.device || !context.queue || !context.module) {
    return {Status::invalid_argument, Stage::validate};
  }
  uint64_t flags;
  auto result = vx_device_query(context.device, VX_CAPS_ISA_FLAGS, &flags);
  if (result != VX_SUCCESS) {
    return native(result, Stage::capability);
  }
  constexpr uint64_t required = VX_ISA_STD_F | VX_ISA_STD_D | VX_ISA_EXT_TCU;
  if (VX_ISA_ARCH(flags) != 64 || (flags & required) != required) {
    return {Status::unsupported, Stage::capability};
  }
  uint64_t threads;
  result = vx_device_query(context.device, VX_CAPS_NUM_THREADS, &threads);
  if (result != VX_SUCCESS) {
    return native(result, Stage::capability);
  }
  if (threads != warp_size) {
    return {Status::unsupported, Stage::capability};
  }
  return {};
}

Outcome native(vx_result_t result, Stage stage) {
  if (result == VX_SUCCESS) {
    return {};
  }
  Status status = Status::rejected;
  if (result == VX_ERR_NOT_SUPPORTED) {
    status = Status::unsupported;
  } else if (result == VX_ERR_OUT_OF_DEVICE_MEMORY || result == VX_ERR_OUT_OF_HOST_MEMORY) {
    status = Status::insufficient_storage;
  }
  return {status, stage, result};
}

Allocation::~Allocation() {
  if (handle_) {
    vx_buffer_release(handle_);
  }
}

Outcome Allocation::allocate(Context context, size_t bytes) {
  if (!bytes || handle_ || !context.device) {
    return {Status::invalid_argument, Stage::allocate};
  }
  if (bytes > PTRDIFF_MAX) {
    return {Status::overflow, Stage::allocate};
  }
  auto status = vx_buffer_create(context.device, bytes, VX_MEM_READ_WRITE, &handle_);
  if (status != VX_SUCCESS) {
    return native(status, Stage::allocate);
  }
  uint64_t address;
  status = vx_buffer_address(handle_, &address);
  if (status != VX_SUCCESS) {
    return native(status, Stage::address);
  }
  buffer_ = {address, bytes};
  Status valid = buffer_.check(bytes);
  return valid == Status::ok ? Outcome{} : Outcome{valid, Stage::address};
}

Outcome Allocation::write(Context context, size_t offset, const void* data, size_t bytes,
                          Stage stage) const {
  if (!bytes) {
    return {};
  }
  Status valid = validate_range(buffer_, offset, data, bytes);
  if (valid != Status::ok) {
    return {valid, stage};
  }
  vx_event_h event{};
  auto status = vx_enqueue_write(context.queue, handle_, offset, data, bytes, 0, nullptr, &event);
  return complete(status, event, stage);
}

Outcome Allocation::read(Context context, size_t offset, void* data, size_t bytes, Stage stage) const {
  if (!bytes) {
    return {};
  }
  Status valid = validate_range(buffer_, offset, data, bytes);
  if (valid != Status::ok) {
    return {valid, stage};
  }
  vx_event_h event{};
  auto status = vx_enqueue_read(context.queue, data, handle_, offset, bytes, 0, nullptr, &event);
  return complete(status, event, stage);
}

Entry::~Entry() {
  if (kernel_) {
    vx_kernel_release(kernel_);
  }
}

Outcome Entry::resolve(Context context, const char* name) {
  if (kernel_ || !context.module || !name) {
    return {Status::invalid_argument, Stage::resolve};
  }
  return native(vx_module_get_kernel(context.module, name, &kernel_), Stage::resolve);
}

Outcome Entry::launch(Context context, const void* args, size_t bytes, Dispatch dispatch,
                      const Allocation& reports, Stage stage) const {
  Status status = dispatch.check();
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  if (!kernel_ || !context.queue || !args || !bytes || dispatch.lanes != warp_size
      || dispatch.reports.address != reports.buffer().address
      || dispatch.reports.bytes > reports.buffer().bytes) {
    return {Status::invalid_argument, Stage::validate};
  }
  size_t report_bytes = dispatch.workers() * sizeof(uint32_t);
  Words flags(dispatch.workers());
  Outcome outcome = reports.write(context, 0, flags.data(), report_bytes, Stage::clear);
  if (!outcome.success()) {
    return outcome;
  }

  vx_launch_info_t launch{};
  launch.struct_size = sizeof(launch);
  launch.kernel = kernel_;
  launch.args_host = args;
  launch.args_size = bytes;
  launch.ndim = 1;
  launch.grid_dim[0] = dispatch.blocks;
  launch.block_dim[0] = dispatch.lanes;
  for (size_t i = 1; i < 3; ++i) {
    launch.grid_dim[i] = 1;
    launch.block_dim[i] = 1;
  }
  for (auto& dim : launch.cluster_dim) {
    dim = 1;
  }
  vx_event_h event{};
  auto submitted = vx_enqueue_launch(context.queue, &launch, 0, nullptr, &event);
  outcome = complete(submitted, event, stage);
  if (!outcome.success()) {
    return outcome;
  }
  outcome = reports.read(context, 0, flags.data(), report_bytes, Stage::read_reports);
  if (!outcome.success()) {
    return outcome;
  }
  uint32_t first = UINT32_MAX;
  status = dispatch.collect({flags.data(), flags.size()}, first);
  if (status != Status::ok) {
    return {status, stage, VX_SUCCESS, UINT32_MAX, first};
  }
  return {};
}

Status grid(size_t items, uint32_t max_blocks, uint32_t& blocks, size_t& bytes) {
  if (!items || !max_blocks) {
    return Status::invalid_shape;
  }
  size_t count = std::min<size_t>(max_blocks, kernels::ceil_div(items, warp_size));
  if (count > UINT32_MAX / warp_size
      || !kernels::checked_mul(count * warp_size, sizeof(uint32_t), bytes)) {
    return Status::overflow;
  }
  blocks = static_cast<uint32_t>(count);
  return Status::ok;
}

} // namespace aigpu::blas::wmma::detail

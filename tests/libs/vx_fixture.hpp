// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_quant/dispatch.hpp"
#include "check.hpp"

#include <vortex2.h>

#include <vector>

namespace fixture {

inline void runtime(vx_result_t result, const char* operation) {
  if (result != VX_SUCCESS) {
    std::fprintf(stderr, "%s failed: %s\n", operation, vx_result_string(result));
    std::exit(1);
  }
}

inline void wait(vx_event_h event) {
  runtime(vx_event_wait_value(event, 1, VX_TIMEOUT_INFINITE), "event wait");
  runtime(vx_event_release(event), "event release");
}

class Device {
public:
  vx_device_h device{};
  vx_queue_h queue{};
  vx_module_h module{};

  Device() {
    runtime(vx_device_open(0, &device), "device open");
    uint64_t isa;
    runtime(vx_device_query(device, VX_CAPS_ISA_FLAGS, &isa), "ISA");
    REQUIRE(VX_ISA_ARCH(isa) == 64);
    REQUIRE((isa & VX_ISA_STD_F) != 0);
    uint64_t lanes;
    runtime(vx_device_query(device, VX_CAPS_NUM_THREADS, &lanes), "threads");
    REQUIRE(lanes == VX_CFG_NUM_THREADS);
    vx_queue_info_t info{};
    info.struct_size = sizeof(info);
    info.priority = VX_QUEUE_PRIORITY_NORMAL;
    runtime(vx_queue_create(device, &info, &queue), "queue create");
    runtime(vx_module_load_file(device, "kernel.vxbin", &module), "module load");
  }

  Device(const Device&) = delete;
  Device& operator=(const Device&) = delete;

  ~Device() {
    runtime(vx_queue_release(queue), "queue release");
    runtime(vx_module_release(module), "module release");
    runtime(vx_device_release(device), "device release");
  }

  template <typename Args>
  void launch(const char* name, const Args& args, uint32_t blocks, uint32_t lanes,
              uint32_t local_bytes = 0) const {
    vx_kernel_h kernel;
    runtime(vx_module_get_kernel(module, name, &kernel), name);
    vx_launch_info_t info{};
    info.struct_size = sizeof(info);
    info.kernel = kernel;
    info.args_host = &args;
    info.args_size = sizeof(args);
    info.ndim = 1;
    info.grid_dim[0] = blocks;
    info.grid_dim[1] = 1;
    info.grid_dim[2] = 1;
    info.block_dim[0] = lanes;
    info.block_dim[1] = 1;
    info.block_dim[2] = 1;
    info.lmem_size = local_bytes;
    for (auto& dim : info.cluster_dim) {
      dim = 1;
    }
    vx_event_h event;
    runtime(vx_enqueue_launch(queue, &info, 0, nullptr, &event), "launch");
    wait(event);
    runtime(vx_kernel_release(kernel), "kernel release");
  }
};

template <typename T>
class Buffer {
public:
  Buffer(const Device& dev, size_t count)
      : device_(dev)
      , count_(count) {
    if (count == 0) {
      return;
    }
    runtime(vx_buffer_create(dev.device, bytes(), VX_MEM_READ_WRITE, &handle_), "allocate");
  }

  Buffer(const Buffer&) = delete;
  Buffer& operator=(const Buffer&) = delete;

  ~Buffer() {
    if (handle_) {
      runtime(vx_buffer_release(handle_), "free");
    }
  }

  aigpu::kernels::Buffer location() const {
    if (!handle_) {
      return {};
    }
    uint64_t address;
    runtime(vx_buffer_address(handle_, &address), "buffer address");
    return {address, bytes()};
  }

  void write(const std::vector<T>& values) const {
    REQUIRE(values.size() == count_);
    if (count_) {
      vx_event_h event;
      runtime(vx_enqueue_write(device_.queue, handle_, 0, values.data(), bytes(),
                               0, nullptr, &event), "write");
      wait(event);
    }
  }

  void fill(T value) const {
    write(std::vector<T>(count_, value));
  }

  std::vector<T> read() const {
    std::vector<T> values(count_);
    if (count_) {
      vx_event_h event;
      runtime(vx_enqueue_read(device_.queue, values.data(), handle_, 0, bytes(),
                              0, nullptr, &event), "read");
      wait(event);
    }
    return values;
  }

private:
  size_t bytes() const {
    return count_ * sizeof(T);
  }

  const Device& device_;
  size_t count_;
  vx_buffer_h handle_{};
};

} // namespace fixture

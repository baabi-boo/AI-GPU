// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/native.hpp>
#include "../src/internal.hpp"

#include <deque>
#include <list>
#include <map>
#include <mutex>

namespace aigpu::b2::native::impl {

using detail::checked_add;
using detail::checked_multiply;
using detail::check_range;
using detail::require;

void check(vx_result_t status, const char* operation);

struct Dispatcher {
  std::mutex mutex;
  std::string driver;
  bool open = false;
};

struct QueueRecord {
  std::weak_ptr<QueueState> queue;
  std::weak_ptr<EventState> event;
};

using Tails = std::list<QueueRecord>;

struct DeviceState {
  explicit DeviceState(std::shared_ptr<Dispatcher> dispatcher);
  ~DeviceState();

  std::shared_ptr<Dispatcher> dispatcher;
  vx_device_h handle = nullptr;
  Capabilities caps{};
  std::uint32_t ordinal = 0;

  // One shared admission order keeps launch dependencies acyclic. The mutex
  // also excludes queue creation and submission during a raw client call.
  std::recursive_mutex mutex;
  bool exclusive = false;
  Tails tails;
  std::weak_ptr<EventState> last_launch;
  std::uint64_t sequence = 0;
  std::weak_ptr<const detail::Domain> domain;
};

class Lock final {
public:
  explicit Lock(DeviceState& device)
      : lock_(device.mutex) {
    require(!device.exclusive, Code::would_deadlock, "native entry inside an exclusive client");
  }

private:
  std::lock_guard<std::recursive_mutex> lock_;
};

struct BufferState {
  ~BufferState();

  std::shared_ptr<DeviceState> device;
  vx_buffer_h handle = nullptr;
  Placement placement = Placement::regular;
  std::uint64_t address = 0;
};

struct ImageData {
  std::vector<std::uint8_t> image;
  std::uint64_t base = 0;
  std::uint64_t size = 0;
  std::size_t payload = 0;
  std::vector<Entry> entries;
};

struct ModuleState {
  ~ModuleState();

  std::shared_ptr<DeviceState> device;
  vx_module_h handle = nullptr;
  std::vector<Entry> entries;
  std::vector<vx_kernel_h> kernels;
  std::map<std::string, std::size_t> names;
};

struct LaunchData {
  LaunchData(Kernel kernel, Geometry geometry, Params params);

  const Kernel kernel;
  const Geometry geometry;
  const Params params;
  const Occupancy resources;
  vx_launch_info_t info{};
};

struct EventState {
  ~EventState();

  std::shared_ptr<DeviceState> device;
  vx_event_h handle = nullptr;
  std::uint64_t id = 0;
  bool profiling = false;
};

struct Pending {
  std::shared_ptr<EventState> event;
  std::shared_ptr<const void> payload;
  std::size_t staging;
};

struct QueueState {
  QueueState(std::shared_ptr<DeviceState> device, QueueOptions options);
  ~QueueState();

  void collect();
  void drain();

  std::shared_ptr<DeviceState> device;
  vx_queue_h handle = nullptr;
  Tails::iterator tail;
  QueueOptions options;
  std::deque<Pending> pending;
  QueueStats stats;
};

struct BridgeState {
  Queue queue;
  std::shared_ptr<const detail::Domain> domain;
};

struct Access {
  template <typename T>
  static const std::shared_ptr<T>& valid(const std::shared_ptr<T>& ptr, const char* reason) {
    require(ptr != nullptr, Code::invalid_handle, reason);
    return ptr;
  }

  static const std::shared_ptr<DeviceState>& state(const Device& device) {
    return valid(device.state_, "empty native device");
  }

  static const std::shared_ptr<BufferState>& state(const Buffer& buffer) {
    return valid(buffer.state_, "empty native buffer");
  }

  static const std::shared_ptr<const ImageData>& state(const Image& image) {
    return valid(image.data_, "empty native image");
  }

  static const std::shared_ptr<ModuleState>& state(const Module& module) {
    return valid(module.state_, "empty native module");
  }

  static const std::shared_ptr<ModuleState>& state(const Kernel& kernel) {
    return valid(kernel.state_, "empty native kernel");
  }

  static const std::shared_ptr<const LaunchData>& state(const Launch& launch) {
    return valid(launch.data_, "empty native launch");
  }

  static const std::shared_ptr<EventState>& state(const Event& event) {
    return valid(event.state_, "empty native event");
  }

  static const std::shared_ptr<EventState>& state(const Timeline& timeline) {
    return valid(timeline.state_, "empty native timeline");
  }

  static const std::shared_ptr<QueueState>& state(const Queue& queue) {
    return valid(queue.state_, "empty native queue");
  }

  static Device device(std::shared_ptr<DeviceState> state) {
    return Device(std::move(state));
  }

  static Buffer buffer(std::shared_ptr<BufferState> state, std::size_t bytes) {
    return Buffer(std::move(state), 0, bytes);
  }

  static Image image(std::shared_ptr<const ImageData> data) {
    return Image(std::move(data));
  }

  static const std::shared_ptr<Lease>& lease(const Buffer& buffer) {
    return buffer.lease_;
  }

  static Buffer pooled(Buffer buffer, std::shared_ptr<Lease> lease) {
    buffer.lease_ = std::move(lease);
    return buffer;
  }

  static void check_address(const Params& params, std::size_t offset) {
    require(offset % 8 == 0, Code::invalid_argument, "unaligned scratch pointer field");
    params.check_write(offset, 8);
  }

  static const BridgeState& bridge(const Bridge& bridge) {
    return *valid(bridge.state_, "empty native bridge");
  }

  static Module module(std::shared_ptr<ModuleState> state) {
    return Module(std::move(state));
  }

  static Kernel kernel(std::shared_ptr<ModuleState> state, std::size_t index) {
    return Kernel(std::move(state), index);
  }

  static Timeline timeline(std::shared_ptr<EventState> state) {
    return Timeline(std::move(state));
  }

  static Event event(std::shared_ptr<EventState> state) {
    return Event(std::move(state));
  }

  static Queue queue(std::shared_ptr<QueueState> state) {
    return Queue(std::move(state));
  }

  static Download download(Event event, std::shared_ptr<std::vector<std::uint8_t>> bytes) {
    return Download(std::move(event), std::move(bytes));
  }
};

inline void same_device(const std::shared_ptr<DeviceState>& a,
                        const std::shared_ptr<DeviceState>& b) {
  require(a == b, Code::wrong_context, "resources belong to different devices");
}

void validate_copy(const DeviceState& device, const Region& destination, const Region& source);
void validate_pattern(const DeviceState& device, const Buffer& destination,
                      const void* pattern, std::size_t bytes);
void validate(const DeviceState& device, const Region& region);
void validate(const DeviceState& device, const Launch& launch);
void validate(const DeviceState& device, const Batch& batch);

} // namespace aigpu::b2::native::impl

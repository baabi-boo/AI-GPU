// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"

#include <ATen/detail/PrivateUse1HooksInterface.h>
#include <c10/core/impl/DeviceGuardImplInterface.h>
#include <torch/library.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <limits>
#include <mutex>

namespace aigpu::framework {
namespace {

std::atomic<DeviceIndex> visible{0};
thread_local DeviceIndex active = 0;
thread_local std::array<c10::StreamId, kMaxDevices> streams{};
std::array<std::atomic<c10::StreamId>, kMaxDevices> issued{};
std::array<std::atomic<bool>, kMaxDevices> initialized{};

struct Activity {
  std::mutex mutex;
  Snapshot totals;
};

Activity& activity(DeviceIndex ordinal) {
  static auto* all = new std::array<Activity, kMaxDevices>();
  return all->at(ordinal);
}

struct Stamp {
  Device device;
  bool timing;
  std::chrono::steady_clock::time_point recorded;
};

class Guard final : public c10::impl::DeviceGuardImplInterface {
public:
  c10::DeviceType type() const override {
    return kType;
  }

  Device exchangeDevice(Device target) const override {
    return Device(kType, select(resolve(target).index()));
  }

  Device getDevice() const override {
    return Device(kType, current());
  }

  void setDevice(Device target) const override {
    select(resolve(target).index());
  }

  void uncheckedSetDevice(Device target) const noexcept override {
    if (target.type() == kType && target.index() >= 0 && target.index() < count()) {
      active = target.index();
    }
  }

  Stream getStream(Device target) const override {
    return current_stream(resolve(target).index());
  }

  Stream getDefaultStream(Device target) const override {
    return Stream(Stream::DEFAULT, resolve(target));
  }

  Stream getNewStream(Device target, int priority) const override {
    return new_stream(resolve(target).index(), priority);
  }

  Stream getStreamFromGlobalPool(Device target, bool high) const override {
    TORCH_CHECK(!high, "aigpu host streams do not support high priority");
    return getNewStream(target, 0);
  }

  Stream exchangeStream(Stream stream) const override {
    return exchange_stream(stream);
  }

  DeviceIndex deviceCount() const noexcept override {
    return count();
  }

  bool queryStream(const Stream& stream) const override {
    validate_stream(stream);
    return true;
  }

  void synchronizeStream(const Stream& stream) const override {
    validate_stream(stream);
    record_barrier(stream.device_index());
  }

  void synchronizeDevice(DeviceIndex ordinal) const override {
    record_barrier(index(ordinal));
  }

  void record(void** event, const Stream& stream, DeviceIndex ordinal,
              c10::EventFlag flag) const override {
    validate_stream(stream);
    TORCH_CHECK(ordinal == -1 || ordinal == stream.device_index(), "incompatible event device");
    TORCH_CHECK(flag == c10::EventFlag::PYTORCH_DEFAULT || flag == c10::EventFlag::BACKEND_DEFAULT,
                "unrecognized event flag");
    auto* stamp = static_cast<Stamp*>(*event);
    if (stamp) {
      TORCH_CHECK(stamp->device == stream.device(), "event belongs to another device");
    } else {
      stamp = new Stamp{stream.device(), flag == c10::EventFlag::BACKEND_DEFAULT, {}};
      *event = stamp;
    }
    stamp->recorded = std::chrono::steady_clock::now();
  }

  void destroyEvent(void* event, DeviceIndex) const noexcept override {
    delete static_cast<Stamp*>(event);
  }

  void block(void*, const Stream& stream) const override {
    validate_stream(stream);
  }

  bool queryEvent(void*) const override {
    return true;
  }

  void synchronizeEvent(void*) const override {
    // All reported timestamps follow synchronous completion.
  }

  double elapsedTime(void* first, void* last, DeviceIndex ordinal) const override {
    const auto* begin = static_cast<const Stamp*>(first);
    const auto* end = static_cast<const Stamp*>(last);
    TORCH_CHECK(begin && end && begin->timing && end->timing, "expected two recorded timing events");
    TORCH_CHECK(begin->device == end->device && (ordinal == -1 || begin->device.index() == ordinal),
                "events belong to different devices");
    return std::chrono::duration<double, std::milli>(end->recorded - begin->recorded).count();
  }

private:
  static void record_barrier(DeviceIndex ordinal) {
    framework::record("host.synchronize", ordinal);
  }
};

class Hooks final : public at::PrivateUse1HooksInterface {
public:
  bool isBuilt() const override {
    return true;
  }

  bool isAvailable() const override {
    return count() > 0;
  }

  DeviceIndex deviceCount() const override {
    return count();
  }

  void setCurrentDevice(DeviceIndex ordinal) const override {
    select(ordinal);
  }

  DeviceIndex getCurrentDevice() const override {
    return current();
  }

  DeviceIndex exchangeDevice(DeviceIndex ordinal) const override {
    return select(ordinal);
  }

  DeviceIndex maybeExchangeDevice(DeviceIndex ordinal) const override {
    return select(ordinal);
  }

  bool hasPrimaryContext(DeviceIndex ordinal) const override {
    return ordinal >= 0 && ordinal < count() && initialized[ordinal].load();
  }

  Device getDeviceFromPtr(void* ptr) const override {
    return owner(ptr);
  }

  const at::Generator& getDefaultGenerator(DeviceIndex ordinal) const override {
    return default_generator(index(ordinal));
  }

  at::Generator getNewGenerator(DeviceIndex ordinal) const override {
    return new_generator(index(ordinal));
  }

  void resizePrivateUse1Bytes(const c10::Storage& storage, size_t bytes) const override {
    resize_storage(storage, bytes);
  }
};

void configure(int64_t devices, int64_t budget) {
  static std::mutex lock;
  std::lock_guard<std::mutex> guard(lock);
  TORCH_CHECK(!count(), "aigpu is already configured");
  TORCH_CHECK(devices > 0 && devices <= static_cast<int64_t>(kMaxDevices),
              "expected one to eight logical devices");
  TORCH_CHECK(budget > 0, "expected a positive per-device memory limit");
  TORCH_CHECK(!at::isPrivateUse1HooksRegistered() && !c10::impl::hasDeviceGuardImpl(kType),
              "another PrivateUse1 provider is already installed");
  static Hooks hooks;
  static Guard device_guard;
  install_limits(static_cast<size_t>(devices), static_cast<size_t>(budget));
  at::RegisterPrivateUse1HooksInterface(&hooks);
  c10::SetAllocator(kType, allocator());
  static c10::impl::DeviceGuardImplRegistrar registrar(kType, &device_guard);
  visible.store(static_cast<DeviceIndex>(devices), std::memory_order_release);
}

} // namespace

DeviceIndex count() noexcept {
  return visible.load(std::memory_order_acquire);
}

DeviceIndex current() noexcept {
  return active;
}

DeviceIndex index(int64_t requested) {
  const int64_t ordinal = requested == -1 ? active : requested;
  TORCH_CHECK(ordinal >= 0 && ordinal < count(), "no logical aigpu device ", requested,
              " in a group of ", static_cast<int>(count()));
  return static_cast<DeviceIndex>(ordinal);
}

Device resolve(std::optional<Device> requested) {
  TORCH_CHECK(!requested || requested->type() == kType, "expected an aigpu device");
  return Device(kType, index(requested ? requested->index() : -1));
}

DeviceIndex select(int64_t ordinal) {
  const auto previous = active;
  active = index(ordinal);
  initialized[active].store(true);
  return previous;
}

Stream current_stream(DeviceIndex ordinal) {
  const auto id = index(ordinal);
  return Stream(Stream::UNSAFE, Device(kType, id), streams[id]);
}

Stream new_stream(DeviceIndex ordinal, int priority) {
  TORCH_CHECK(!priority, "only default priority is supported by the synchronous host executor");
  const auto id = index(ordinal);
  auto previous = issued[id].load();
  do {
    TORCH_CHECK(previous < std::numeric_limits<c10::StreamId>::max(), "stream IDs exhausted");
  } while (!issued[id].compare_exchange_weak(previous, previous + 1));
  return Stream(Stream::UNSAFE, Device(kType, id), previous + 1);
}

void validate_stream(Stream stream) {
  auto ordinal = stream.device_index();
  TORCH_CHECK(stream.device_type() == kType && ordinal >= 0 && ordinal < count()
                  && stream.id() >= 0 && stream.id() <= issued[ordinal].load(),
              "unknown aigpu stream");
}

Stream exchange_stream(Stream stream) {
  validate_stream(stream);
  const auto id = stream.device_index();
  const auto old = current_stream(id);
  streams[id] = stream.id();
  return old;
}

void record(const std::string& name, DeviceIndex ordinal, int64_t items) {
  auto& data = activity(index(ordinal));
  std::lock_guard<std::mutex> guard(data.mutex);
  auto& value = data.totals[name];
  constexpr auto largest = std::numeric_limits<int64_t>::max();
  TORCH_INTERNAL_ASSERT(items >= 0);
  value = items > largest - value ? largest : value + items;
}

std::vector<std::string> counter_names(int64_t ordinal) {
  auto& data = activity(index(ordinal));
  std::lock_guard<std::mutex> guard(data.mutex);
  std::vector<std::string> names;
  names.reserve(data.totals.size());
  for (const auto& item : data.totals) {
    names.push_back(item.first);
  }
  std::sort(names.begin(), names.end());
  return names;
}

int64_t counter(int64_t ordinal, const std::string& name) {
  auto& data = activity(index(ordinal));
  std::lock_guard<std::mutex> guard(data.mutex);
  auto it = data.totals.find(name);
  return it == data.totals.end() ? 0 : it->second;
}

void reset_counters(int64_t ordinal) {
  auto& data = activity(index(ordinal));
  std::lock_guard<std::mutex> guard(data.mutex);
  data.totals.clear();
}

TORCH_LIBRARY(aigpu_runtime, module) {
  module.def("configure(int devices, int budget) -> ()", configure);
  module.def("device_count() -> int", []() -> int64_t { return count(); });
  module.def("current_device() -> int", []() -> int64_t { return current(); });
  module.def("exchange_device(int ordinal) -> int", [](int64_t value) -> int64_t { return select(value); });
  module.def("current_stream(int ordinal) -> int", [](int64_t ordinal) -> int64_t {
    return current_stream(index(ordinal)).id();
  });
  module.def("exchange_stream(int ordinal, int stream) -> int", [](int64_t ordinal, int64_t stream) -> int64_t {
    return exchange_stream(Stream(Stream::UNSAFE, Device(kType, index(ordinal)), stream)).id();
  });
  module.def("synchronize(int ordinal) -> ()", [](int64_t ordinal) {
    Guard().synchronizeDevice(index(ordinal));
  });
  module.def("set_limit(int ordinal, int bytes) -> ()", set_limit);
  module.def("memory_stats(int ordinal) -> int[]", memory_stats);
  module.def("reset_peak(int ordinal) -> ()", reset_peak);
  module.def("counter_names(int ordinal) -> str[]", counter_names);
  module.def("counter(int ordinal, str name) -> int", counter);
  module.def("reset_counters(int ordinal) -> ()", reset_counters);
}

} // namespace aigpu::framework

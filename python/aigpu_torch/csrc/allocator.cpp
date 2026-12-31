// SPDX-License-Identifier: Apache-2.0
#include "context.hpp"

#include <ATen/EmptyTensor.h>
#include <c10/core/impl/alloc_cpu.h>
#include <c10/util/Exception.h>

#include <algorithm>
#include <array>
#include <cstring>
#include <limits>
#include <map>
#include <mutex>

namespace aigpu::framework {
namespace {

struct Counters {
  size_t limit = 0;
  size_t allocated = 0;
  size_t peak = 0;
  size_t blocks = 0;
  size_t peak_blocks = 0;
  int64_t successful = 0;
  int64_t freed = 0;
  int64_t denied = 0;
};

struct Extent {
  DeviceIndex ordinal;
  size_t bytes;
};

class HostPool final : public c10::Allocator {
public:
  void initialize(size_t devices, size_t limit) {
    std::lock_guard<std::mutex> lock(mutex_);
    for (size_t i = 0; i < devices; ++i) {
      totals_[i].limit = limit;
    }
  }

  void limit(DeviceIndex ordinal, size_t bytes) {
    std::lock_guard<std::mutex> lock(mutex_);
    Counters& state = totals_[ordinal];
    TORCH_CHECK(bytes >= state.allocated, "limit would exclude live tensor allocations");
    state.limit = bytes;
  }

  Counters stats(DeviceIndex ordinal) const {
    std::lock_guard<std::mutex> lock(mutex_);
    return totals_[ordinal];
  }

  void reset(DeviceIndex ordinal) {
    std::lock_guard<std::mutex> lock(mutex_);
    Counters& state = totals_[ordinal];
    state.peak = state.allocated;
    state.peak_blocks = state.blocks;
  }

  static HostPool& instance() {
    // Tensor storage may outlive Python and other static destructors.
    static auto* shared = new HostPool();
    return *shared;
  }

  c10::DataPtr allocate(size_t bytes) override {
    return allocate_for(index(current()), bytes);
  }

  c10::DataPtr allocate_for(DeviceIndex ordinal, size_t bytes) {
    const auto device = Device(kType, ordinal);
    if (!bytes) {
      return {nullptr, device};
    }
    std::lock_guard<std::mutex> lock(mutex_);
    Counters& state = totals_[ordinal];
    if (bytes > state.limit - state.allocated) {
      ++state.denied;
      TORCH_CHECK_WITH(OutOfMemoryError, false,
                       "aigpu:", static_cast<int>(ordinal), " host-backed memory limit. Requested ",
                       bytes, " bytes with ", state.allocated, " in use out of ", state.limit);
    }
    void* ptr = nullptr;
    try {
      ptr = c10::alloc_cpu(bytes);
      const auto address = reinterpret_cast<uintptr_t>(ptr);
      auto inserted = allocations_.emplace(address, Extent{ordinal, bytes});
      TORCH_INTERNAL_ASSERT(inserted.second);
    } catch (...) {
      if (ptr) {
        c10::free_cpu(ptr);
      }
      ++state.denied;
      throw;
    }
    ++state.blocks;
    ++state.successful;
    state.allocated += bytes;
    state.peak = std::max(state.peak, state.allocated);
    state.peak_blocks = std::max(state.peak_blocks, state.blocks);
    return {ptr, ptr, release, device};
  }

  c10::DeleterFnPtr raw_deleter() const override {
    return release;
  }

  void copy_data(void* dest, const void* src, std::size_t count) const override {
    if (count) {
      std::memmove(dest, src, count);
    }
  }

  Extent containing(const void* ptr) const {
    std::lock_guard<std::mutex> lock(mutex_);
    const auto address = reinterpret_cast<uintptr_t>(ptr);
    auto it = allocations_.upper_bound(address);
    TORCH_CHECK(it != allocations_.begin(), "unrecognized aigpu storage");
    --it;
    const auto offset = address - it->first;
    TORCH_CHECK(offset < it->second.bytes, "address is outside live aigpu storage");
    return {it->second.ordinal, it->second.bytes - offset};
  }

private:
  static void release(void* ptr) noexcept {
    if (ptr) {
      instance().deallocate(ptr);
    }
  }

  void deallocate(void* ptr) noexcept {
    {
      std::lock_guard<std::mutex> lock(mutex_);
      auto it = allocations_.find(reinterpret_cast<uintptr_t>(ptr));
      if (it == allocations_.end()) {
        std::terminate();
      }
      auto& state = totals_[it->second.ordinal];
      state.allocated -= it->second.bytes;
      --state.blocks;
      ++state.freed;
      allocations_.erase(it);
    }
    c10::free_cpu(ptr);
  }

  mutable std::mutex mutex_;
  std::map<uintptr_t, Extent> allocations_;
  std::array<Counters, kMaxDevices> totals_{};
};

} // namespace

void install_limits(size_t devices, size_t bytes) {
  TORCH_CHECK(devices && devices <= kMaxDevices && bytes, "invalid host memory configuration");
  HostPool::instance().initialize(devices, bytes);
}

c10::Allocator* allocator() {
  return &HostPool::instance();
}

Device owner(void* ptr) {
  return Device(kType, HostPool::instance().containing(ptr).ordinal);
}

void set_limit(int64_t ordinal, int64_t bytes) {
  TORCH_CHECK(bytes > 0, "memory budget must be positive");
  HostPool::instance().limit(index(ordinal), static_cast<size_t>(bytes));
}

std::vector<int64_t> memory_stats(int64_t ordinal) {
  const auto s = HostPool::instance().stats(index(ordinal));
  return {static_cast<int64_t>(s.limit), static_cast<int64_t>(s.allocated),
          static_cast<int64_t>(s.peak), static_cast<int64_t>(s.blocks),
          static_cast<int64_t>(s.peak_blocks), s.successful, s.freed, s.denied};
}

void reset_peak(int64_t ordinal) {
  HostPool::instance().reset(index(ordinal));
}

void validate_storage(const Tensor& tensor) {
  TORCH_CHECK(tensor.device().type() == kType && tensor.layout() == at::kStrided,
              "expected a strided aigpu tensor");
  const auto& storage = tensor.storage();
  TORCH_CHECK(storage.device() == tensor.device(), "storage device differs from tensor");
  if (!tensor.numel()) {
    return;
  }
  auto extent = HostPool::instance().containing(storage.data());
  const auto bytes = at::detail::computeStorageNbytes(
      tensor.sizes(), tensor.strides(), tensor.element_size(), tensor.storage_offset());
  TORCH_CHECK(extent.ordinal == tensor.device().index() && bytes <= storage.nbytes()
                  && storage.nbytes() <= extent.bytes,
              "tensor no longer fits its aigpu allocation");
}

void resize_storage(const c10::Storage& storage, size_t bytes) {
  TORCH_CHECK(storage.resizable() && storage.allocator() == allocator(),
              "aigpu resize requires resizable local storage");
  const Device device = resolve(storage.device());
  const auto previous = storage.nbytes();
  if (bytes == previous) {
    return;
  }
  auto& pool = HostPool::instance();
  if (previous) {
    const auto before = pool.containing(storage.data());
    TORCH_CHECK(before.ordinal == device.index() && before.bytes >= previous,
                "inconsistent aigpu allocation before resize");
  }
  // The old block is still charged until the replacement is valid.
  // An allocation failure cannot invalidate any view of the old data.
  auto replacement = pool.allocate_for(device.index(), bytes);
  const size_t length = std::min(previous, bytes);
  if (length) {
    std::memcpy(replacement.get(), storage.data(), length);
  }
  storage.set_data_ptr(std::move(replacement));
  storage.set_nbytes(bytes);
}

} // namespace aigpu::framework

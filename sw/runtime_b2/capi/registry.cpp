// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstdio>

namespace aigpu::b2::capi {
namespace {

thread_local char diagnostic[512];

struct Slot {
  std::uint32_t generation = 1;
  std::uint32_t next = 0;
  std::uint32_t references = 0;
  std::shared_ptr<Payload> payload;
};

std::uint32_t number(aigpuHandle handle) {
  return static_cast<std::uint32_t>(handle);
}

class Registry final {
public:
  ~Registry() {
    // Destructors can reenter the API. Mark the table unavailable first
    // and drain the payloads without holding the registry mutex.
    std::vector<Slot> remaining;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      closing_ = true;
      remaining.swap(slots_);
    }
  }

  aigpuHandle reserve() {
    std::lock_guard<std::mutex> lock(mutex_);
    require(!closing_, Code::closed, "handle table shutting down");
    std::uint32_t id;
    if (free_ != 0) {
      id = free_;
      free_ = slots_[id - 1].next;
    } else {
      require(slots_.size() < UINT32_MAX, Code::out_of_memory, "handle table full");
      slots_.emplace_back();
      id = static_cast<std::uint32_t>(slots_.size());
    }
    return (static_cast<aigpuHandle>(slots_[id - 1].generation) << 32) | id;
  }

  void abandon(aigpuHandle handle) noexcept {
    std::lock_guard<std::mutex> lock(mutex_);
    recycle(number(handle));
  }

  void publish(aigpuHandle handle, std::shared_ptr<Payload> payload) noexcept {
    std::lock_guard<std::mutex> lock(mutex_);
    Slot& slot = slots_[number(handle) - 1];
    slot.payload = std::move(payload);
    slot.references = 1;
  }

  std::shared_ptr<Payload> find(aigpuHandle handle) {
    std::lock_guard<std::mutex> lock(mutex_);
    return checked(handle).payload;
  }

  void retain(aigpuHandle handle) {
    std::lock_guard<std::mutex> lock(mutex_);
    Slot& slot = checked(handle);
    require(slot.references < UINT32_MAX, Code::out_of_range, "reference count exhausted");
    ++slot.references;
  }

  void release(aigpuHandle handle) {
    std::shared_ptr<Payload> retired;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      Slot& slot = checked(handle);
      if (--slot.references == 0) {
        retired = std::move(slot.payload);
        recycle(number(handle));
      }
    }
  }

private:
  Slot& checked(aigpuHandle handle) {
    const auto id = number(handle);
    require(!closing_, Code::closed, "handle table shutting down");
    require(id != 0 && id <= slots_.size(), Code::invalid_handle, "unknown handle");
    Slot& slot = slots_[id - 1];
    require(slot.generation == handle >> 32 && slot.references != 0,
            Code::invalid_handle, "stale or unpublished handle");
    return slot;
  }

  void recycle(std::uint32_t id) noexcept {
    Slot& slot = slots_[id - 1];
    // Retire exhausted slots instead of letting a stale token become valid.
    if (slot.generation < UINT32_MAX) {
      ++slot.generation;
      slot.next = free_;
      free_ = id;
    }
  }

  std::mutex mutex_;
  std::vector<Slot> slots_;
  std::uint32_t free_ = 0;
  bool closing_ = false;
};

Registry& table() {
  static Registry instance;
  return instance;
}

} // namespace

aigpuHandle reserve_slot() {
  return table().reserve();
}

void abandon_slot(aigpuHandle handle) noexcept {
  table().abandon(handle);
}

void publish(aigpuHandle handle, std::shared_ptr<Payload> payload) noexcept {
  table().publish(handle, std::move(payload));
}

std::shared_ptr<Payload> lookup(aigpuHandle handle) {
  return table().find(handle);
}

aigpuResult finish(Code code, const char* message) noexcept {
  std::snprintf(diagnostic, sizeof(diagnostic), "%s", message);
  return status(code);
}

std::string label(const char* text) {
  require(text != nullptr, Code::invalid_argument, "missing label");
  std::size_t length = 0;
  while (length < AIGPU_LABEL_CAPACITY && text[length]) {
    ++length;
  }
  require(length > 0 && length < AIGPU_LABEL_CAPACITY, Code::invalid_argument,
          "label requires 1 to 256 bytes");
  return std::string(text, length);
}

void copy_bytes(const void* source, std::size_t count, void* destination,
                std::size_t capacity, std::size_t* bytes) {
  require(destination || capacity == 0, Code::invalid_argument, "missing copy destination");
  output(bytes) = count;
  if (destination) {
    require(capacity >= count, Code::out_of_range, "destination too small");
    if (count != 0) {
      std::memcpy(destination, source, count);
    }
  }
}

void copy_text(const std::string& text, char* destination, std::size_t capacity, std::size_t* bytes) {
  copy_bytes(text.c_str(), text.size() + 1, destination, capacity, bytes);
}

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

std::uint32_t aigpuApiVersion() {
  return AIGPU_API_VERSION;
}

const char* aigpuResultName(aigpuResult result) {
  return name(static_cast<Code>(result));
}

const char* aigpuLastError() {
  return diagnostic;
}

aigpuResult aigpuHandleType(aigpuHandle object, aigpuObjectType* type) {
  return invoke([&] {
    output(type) = lookup(object)->type;
  });
}

aigpuResult aigpuRetain(aigpuHandle object) {
  return invoke([&] {
    table().retain(object);
  });
}

aigpuResult aigpuRelease(aigpuHandle object) {
  return invoke([&] {
    table().release(object);
  });
}

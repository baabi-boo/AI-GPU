// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstdio>
#include <unordered_map>

namespace aigpu::ccl::capi {
namespace {

thread_local char diagnostic[512]{};

struct Entry {
  Object object;
  std::size_t references;
};

// Never reuse a handle. Entries exist only while explicitly retained.
// The prefix keeps ordinary B2 handle values out of the CCL namespace.
class Registry final {
public:
  aigpuCclHandle add(Object object) {
    std::lock_guard<std::mutex> lock(mutex_);
    require(next_ < limit, Code::resource_limit, "collective handle namespace exhausted");
    auto id = next_;
    entries_.emplace(id, Entry{std::move(object), 1});
    ++next_;
    return id;
  }

  Object get(aigpuCclHandle handle) {
    std::lock_guard<std::mutex> lock(mutex_);
    return entry(handle).object;
  }

  void retain(aigpuCclHandle handle) {
    std::lock_guard<std::mutex> lock(mutex_);
    auto& count = entry(handle).references;
    require(count < SIZE_MAX, Code::resource_limit, "collective reference count exhausted");
    ++count;
  }

  void release(aigpuCclHandle handle) {
    // Release large rank workspaces after dropping the registry lock.
    decltype(entries_)::node_type removed;
    {
      std::lock_guard<std::mutex> lock(mutex_);
      if (--entry(handle).references == 0) {
        removed = entries_.extract(handle);
      }
    }
  }

private:
  Entry& entry(aigpuCclHandle handle) {
    auto position = entries_.find(handle);
    if (position == entries_.end()) {
      throw HandleError{"unknown or released collective handle"};
    }
    return position->second;
  }

#ifdef AIGPU_CCL_DISTRIBUTED
  // Portable and Linux-extension libraries may coexist in one host
  // application. A plan cannot cross between independent registries.
  static constexpr std::uint64_t limit = UINT64_C(0xcf00000000000000);
  std::uint64_t next_ = UINT64_C(0xce00000000000001);
#else
  static constexpr std::uint64_t limit = UINT64_C(0xcd00000000000000);
  std::uint64_t next_ = UINT64_C(0xcc00000000000001);
#endif
  std::mutex mutex_;
  std::unordered_map<aigpuCclHandle, Entry> entries_;
};

Registry& registry() {
  static Registry instance;
  return instance;
}

} // namespace

Object find(aigpuCclHandle handle) {
  return registry().get(handle);
}

aigpuCclHandle publish(Object object) {
  return registry().add(std::move(object));
}

aigpuCclStatus record(aigpuCclStatus code, const char* message) noexcept {
  std::snprintf(diagnostic, sizeof(diagnostic), "%s", message);
  return code;
}

aigpuCclStatus status(Code code) noexcept {
  switch (code) {
  case Code::invalid_argument:
    return AIGPU_CCL_INVALID_ARGUMENT;
  case Code::invalid_rank:
    return AIGPU_CCL_INVALID_RANK;
  case Code::invalid_shape:
    return AIGPU_CCL_INVALID_SHAPE;
  case Code::overflow:
    return AIGPU_CCL_OVERFLOW;
  case Code::unsupported:
    return AIGPU_CCL_UNSUPPORTED;
  case Code::resource_limit:
    return AIGPU_CCL_RESOURCE_LIMIT;
  case Code::disconnected:
    return AIGPU_CCL_DISCONNECTED;
  case Code::non_finite:
    return AIGPU_CCL_NON_FINITE;
  case Code::invalid_order:
    return AIGPU_CCL_INVALID_ORDER;
  case Code::corrupt_message:
    return AIGPU_CCL_CORRUPT_MESSAGE;
  case Code::transport_error:
    return AIGPU_CCL_TRANSPORT_ERROR;
  case Code::timeout:
    return AIGPU_CCL_TIMEOUT;
  case Code::aborted:
    return AIGPU_CCL_ABORTED;
  case Code::internal_error:
    return AIGPU_CCL_INTERNAL_ERROR;
  }
  return AIGPU_CCL_INTERNAL_ERROR;
}

} // namespace aigpu::ccl::capi

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

std::uint32_t aigpuCclVersion() {
  return AIGPU_CCL_API_VERSION;
}

const char* aigpuCclStatusName(aigpuCclStatus value) {
  switch (value) {
  case AIGPU_CCL_OK:
    return "ok";
  case AIGPU_CCL_INVALID_HANDLE:
    return "invalid_handle";
  case AIGPU_CCL_NO_MEMORY:
    return "no_memory";
  default:
    for (std::uint32_t i = 0; i <= static_cast<std::uint32_t>(Code::internal_error); ++i) {
      const auto code = static_cast<Code>(i);
      if (status(code) == value) {
        return name(code);
      }
    }
    return "unknown";
  }
}

const char* aigpuCclLastError() {
  return diagnostic;
}

aigpuCclStatus aigpuCclRetain(aigpuCclHandle object) {
  return protect([&] { registry().retain(object); });
}

aigpuCclStatus aigpuCclRelease(aigpuCclHandle object) {
  return protect([&] { registry().release(object); });
}

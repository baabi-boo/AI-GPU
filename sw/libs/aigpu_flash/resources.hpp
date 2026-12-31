// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <type_traits>

namespace aigpu::flash::native {

/// Session extensions own their device allocations until release or
/// session shutdown. They execute behind the same gate as launches.
/// Clear extensions before destroying their borrowed Vortex handles.
class Resource {
public:
  virtual ~Resource() = default;
  virtual uint64_t retained() const noexcept = 0;
};

class Resources {
public:
  Resources() = default;
  Resources(const Resources&) = delete;
  Resources& operator=(const Resources&) = delete;

  template <typename T>
  T& get() {
    static_assert(std::is_base_of<Resource, T>::value);
    static char key;
    auto found = items_.find(&key);
    if (found == items_.end()) {
      auto value = std::make_unique<T>();
      found = items_.emplace(&key, std::move(value)).first;
    }
    return static_cast<T&>(*found->second);
  }

  uint64_t available(uint64_t total) const noexcept {
    for (const auto& item : items_) {
      uint64_t used = item.second->retained();
      if (used >= total) {
        return 0;
      }
      total -= used;
    }
    return total;
  }

  void clear() noexcept {
    items_.clear();
  }

private:
  std::map<const void*, std::unique_ptr<Resource>> items_;
};

} // namespace aigpu::flash::native

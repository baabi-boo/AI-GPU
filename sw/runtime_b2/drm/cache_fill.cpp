// SPDX-License-Identifier: Apache-2.0
#include "cache.hpp"

namespace aigpu::b2::drm {
namespace {

/// A page boundary can split the last few bytes of a pattern. Emit
/// its longest repeated prefix, then a power-of-two fragment at a time
/// until the next page starts at a potentially different phase.
struct Fragment {
  std::array<std::uint8_t, 16> data{};
  std::size_t bytes;
  std::size_t width;
};

Fragment fragment(const std::uint8_t* pattern, std::size_t width, std::size_t done,
                  std::size_t available) {
  Fragment part;
  part.width = width;
  while (part.width > available) {
    part.width /= 2;
  }
  // A shortened pattern must never be repeated. With the largest
  // power of two that fits, there is room for exactly one copy.
  part.bytes = available - available % part.width;
  for (std::size_t i = 0; i < part.width; ++i) {
    part.data[i] = pattern[(done + i) % width];
  }
  return part;
}

} // namespace

void PageCache::fill(const Region& destination, const void* pattern, std::size_t width,
                     std::uint64_t expected) const {
  auto& lease = *impl::CacheAccess::checked(*this, destination);
  impl::validate_pattern(destination.size(), pattern, width);
  auto budget = impl::fault_limit(destination);
  impl::Lock lock(lease.mutex);
  auto range = impl::checked_range(destination, expected, DRM_AIGPU_ACCESS_WRITE);
  Progress progress{0, range.version};
  while (progress.completed < destination.size()) {
    std::size_t page_left = DRM_AIGPU_PAGE_BYTES - range.offset % DRM_AIGPU_PAGE_BYTES;
    auto remaining = static_cast<std::size_t>(destination.size() - progress.completed);
    auto part = fragment(static_cast<const std::uint8_t*>(pattern), width, progress.completed,
                         std::min(page_left, remaining));
    __u64 version = 0;
    int status = ag_fill(lease.api(), lease.id(), range, part.data.data(), part.width,
                         part.bytes, &version);
    if (status == -EAGAIN || status == -EBUSY) {
      impl::demand(lease, status, budget, progress);
      continue;
    }
    impl::check(status, "fill DRM page", progress);
    progress.completed += part.bytes;
    progress.guard = version;
    range.version = version;
    range.offset += part.bytes;
  }
}

} // namespace aigpu::b2::drm

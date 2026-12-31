// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {
namespace impl {

drm_aigpu_range checked_range(const Region& region, std::uint64_t expected,
                              std::uint32_t access) {
  const auto& object = *Access::object(region);
  auto info = object.info();
  if (expected && expected != info.version) {
    throw DriverError(-ESTALE, "check DRM data version");
  }
  if (access & ~info.access) {
    throw DriverError(-EACCES, "check DRM object rights");
  }
  if (!region.mapped()) {
    return {object.handle, region.offset(), info.version};
  }
  if (access & ~rights(Access::mapping(region)->access)) {
    throw DriverError(-EACCES, "check DRM mapping rights");
  }
  return {0, region.address(), object.lease->memory().revision};
}

void demand(LeaseState& lease, int status, std::size_t& budget, Progress prefix) {
  if (!budget) {
    throw DriverError(-ELOOP, "retry DRM page fault", prefix);
  }
  --budget;
  if (lease.policy == FaultPolicy::manual) {
    throw DriverError(status, "transfer DRM pages", prefix);
  }
  check(lease.service(), "service DRM page fault", prefix);
}

// An unrelated pending miss may need resolving before this extent can
// fault. Each additional successful service must establish a new page.
std::size_t fault_limit(const Region& region) {
  constexpr std::size_t page = DRM_AIGPU_PAGE_BYTES;
  return 2 + (region.offset() % page + region.size() - 1) / page;
}

static void transfer(const Region& region, const std::uint8_t* source, std::uint8_t* destination,
                     std::uint64_t expected) {
  auto& lease = *Access::object(region)->lease;
  Lock lock(lease.mutex);
  auto range = checked_range(region, expected, source ? DRM_AIGPU_ACCESS_WRITE : DRM_AIGPU_ACCESS_READ);
  auto remaining = region.size();
  auto budget = fault_limit(region);
  Progress prefix{0, range.version};
  bool align = lease.policy == FaultPolicy::working_set
            && Access::object(region)->domain == Domain::managed;
  static_assert(!(DRM_AIGPU_PAGE_BYTES % DRM_AIGPU_IO_BYTES));
  while (remaining) {
    // Subsequent chunks in ag_upload and ag_download use the full
    // inline payload. Align their start so each packet touches at most
    // one managed page, even with a one-page resident quota.
    auto count = remaining;
    auto delta = static_cast<std::size_t>(range.offset % DRM_AIGPU_IO_BYTES);
    if (align && delta) {
      count = std::min(remaining, DRM_AIGPU_IO_BYTES - delta);
    }
    ag_progress part{};
    int status;
    if (source) {
      status = ag_upload(lease.api(), lease.id(), range, source + prefix.completed, count, &part);
      accumulate(lease.stats.host_written_bytes, part.completed);
    } else {
      status = ag_download(lease.api(), lease.id(), range, destination + prefix.completed, count, &part);
      accumulate(lease.stats.host_read_bytes, part.completed);
    }
    if (part.completed > count || (!status && part.completed != count)) {
      throw DriverError(-EPROTO, "verify DRM transfer progress", prefix);
    }
    if (part.completed) {
      remaining -= part.completed;
      prefix.completed += part.completed;
      prefix.guard = part.version;
      range.offset += part.completed;
      range.version = part.version;
    }
    if (status == -EAGAIN || status == -EBUSY) {
      demand(lease, status, budget, prefix);
    } else {
      check(status, source ? "upload DRM bytes" : "download DRM bytes", prefix);
    }
  }
}

void download(const Region& region, void* destination, std::uint64_t expected) {
  transfer(region, nullptr, static_cast<std::uint8_t*>(destination), expected);
}

void validate_pattern(std::size_t bytes, const void* pattern, std::size_t width) {
  require(pattern && width && width <= 16 && !(width & (width - 1)) && bytes % width == 0,
          Code::invalid_argument, "invalid DRM fill pattern");
}

} // namespace impl

std::vector<std::uint8_t> Region::read(std::uint64_t expected) const {
  impl::Access::object(*this);
  std::vector<std::uint8_t> result(size_);
  impl::download(*this, result.data(), expected);
  return result;
}

void Region::write(const void* source, std::size_t bytes, std::uint64_t expected) const {
  impl::Access::object(*this);
  impl::require(source && bytes == size_, Code::invalid_argument, "DRM upload length mismatch");
  impl::transfer(*this, static_cast<const std::uint8_t*>(source), nullptr, expected);
}

void Region::fill(const void* pattern, std::size_t width, std::uint64_t expected) const {
  auto& lease = *impl::Access::object(*this)->lease;
  impl::validate_pattern(size_, pattern, width);
  impl::Lock lock(lease.mutex);
  auto range = impl::checked_range(*this, expected, DRM_AIGPU_ACCESS_WRITE);
  auto budget = impl::fault_limit(*this);
  for (;;) {
    int status = ag_fill(lease.api(), lease.id(), range, pattern, width, size_, nullptr);
    if (status != -EAGAIN && status != -EBUSY) {
      impl::check(status, "fill DRM extent", {0, range.version});
      return;
    }
    impl::demand(lease, status, budget, {0, range.version});
  }
}

} // namespace aigpu::b2::drm

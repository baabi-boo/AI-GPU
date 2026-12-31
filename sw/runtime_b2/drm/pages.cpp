// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {
namespace impl {

std::size_t page_extent(const Region& region) {
  const auto& object = *Access::object(region);
  const auto end = region.offset() + region.size();
  require(object.domain == Domain::managed, Code::invalid_argument, "expected managed DRM storage");
  require(region.offset() % DRM_AIGPU_PAGE_BYTES == 0, Code::invalid_argument,
          "unaligned DRM page origin");
  if (end == object.logical) {
    return object.storage - region.offset();
  }
  require(end % DRM_AIGPU_PAGE_BYTES == 0, Code::invalid_argument, "unaligned DRM page end");
  return region.size();
}

drm_aigpu_range page_range(const Region& region, std::uint64_t expected) {
  const auto& object = *Access::object(region);
  return {object.handle, region.offset(), expected};
}

} // namespace impl

using impl::Access;
using impl::Lock;
using impl::check;

std::vector<ag_page_status> Region::pages(bool clear_marks) const {
  const auto count = impl::page_extent(*this) / DRM_AIGPU_PAGE_BYTES;
  auto& lease = *object_->lease;
  auto range = impl::page_range(*this, 0);
  std::vector<ag_page_status> result(count);
  ag_progress progress{};
  Lock lock(lease.mutex);
  int status = ag_pages(lease.api(), lease.id(), range, count, clear_marks, result.data(), &progress);
  check(status, "read managed DRM pages", {progress.completed, progress.version});
  return result;
}

void Region::prefetch(Domain where) const {
  const auto bytes = impl::page_extent(*this);
  const auto domain = impl::resident_domain(where);
  auto& lease = *object_->lease;
  auto range = impl::page_range(*this, 0);
  ag_progress progress{};
  Lock lock(lease.mutex);
  int status = ag_prefetch(lease.api(), lease.id(), range, bytes, domain, &progress);
  check(status, "prefetch managed DRM pages", {progress.completed, progress.version});
}

void Region::discard(std::uint64_t expected) const {
  const auto bytes = impl::page_extent(*this);
  auto& lease = *object_->lease;
  auto range = impl::page_range(*this, expected);
  ag_progress progress{};
  Lock lock(lease.mutex);
  int status = ag_discard(lease.api(), lease.id(), range, bytes, &progress);
  check(status, "discard managed DRM pages", {progress.completed, progress.version});
}

} // namespace aigpu::b2::drm

// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"
#include "../drm/state.hpp"

#include <aigpu/drm_checkpoint.hpp>

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Code;
using aigpu::b2::Mode;

namespace {

void download(aigpuDrmRegion region, void* destination, size_t bytes, uint64_t guard, bool inspect) {
  auto view = get<Region>(region);
  require(destination && bytes == view->size(), Code::invalid_argument, "wrong read extent");
  auto data = inspect ? Checkpoint::inspect(*view, guard) : view->read(guard);
  require(data.size() == bytes, Code::internal_error, "unexpected read length");
  std::memcpy(destination, data.data(), bytes);
}

} // namespace

aigpuResult aigpuDrmRegionSlice(aigpuDrmRegion region, size_t offset, size_t bytes,
                               aigpuDrmRegion* slice) {
  return driver::object<Region>(slice, [&] { return get<Region>(region)->slice(offset, bytes); });
}

aigpuResult aigpuDrmRegionInfo(aigpuDrmRegion region, aigpuDrmView* info) {
  return driver::query(info, [&] {
    // Take one coherent snapshot of backing permissions, view rights and version.
    auto view = get<Region>(region);
    const auto& object = *impl::Access::object(*view);
    impl::Lock lock(object.lease->mutex);
    auto bo = object.info();
    auto access = (bo.access & DRM_AIGPU_ACCESS_WRITE) ? Mode::read_write : Mode::read;
    if (view->mapped()) {
      access = impl::Access::mapping(*view)->access;
    }
    return aigpuDrmView{bo, view->offset(), view->size(), view->mapped() ? view->address() : 0,
                        static_cast<aigpuAccess>(access)};
  });
}

aigpuResult aigpuDrmRegionRelation(aigpuDrmRegion left, aigpuDrmRegion right, uint32_t* relation) {
  return driver::query(relation, [&] {
    auto a = get<Region>(left);
    auto b = get<Region>(right);
    return (a->overlaps(*b) ? AIGPU_DRM_OVERLAPS : 0)
         | (a->contains(*b) ? AIGPU_DRM_CONTAINS : 0)
         | (b->contains(*a) ? AIGPU_DRM_CONTAINED : 0);
  });
}

aigpuResult aigpuDrmWindowInit(aigpuDrmWindow* window) {
  return driver::query(window, [] {
    Placement p;
    return aigpuDrmWindow{p.begin, p.end, p.alignment, p.before, p.after, p.high};
  });
}

aigpuResult aigpuDrmRegionMap(aigpuDrmRegion whole, aigpuAccess access, const aigpuDrmWindow* window,
                             aigpuDrmRegion* mapped) {
  return driver::object<Region>(mapped, [&] {
    auto placement = window ? driver::placement(*window) : Placement{};
    return get<Region>(whole)->map(mode(access), placement);
  });
}

aigpuResult aigpuDrmRegionProtect(aigpuDrmRegion mapped, aigpuAccess access) {
  return driver::call([&] { get<Region>(mapped)->protect(mode(access)); });
}

aigpuResult aigpuDrmRegionSeal(aigpuDrmRegion whole) {
  return driver::call([&] { get<Region>(whole)->seal(); });
}

aigpuResult aigpuDrmRegionRead(aigpuDrmRegion region, void* destination, size_t bytes, uint64_t guard) {
  return driver::call([&] { download(region, destination, bytes, guard, false); });
}

aigpuResult aigpuDrmRegionInspect(aigpuDrmRegion region, void* destination, size_t bytes, uint64_t guard) {
  return driver::call([&] { download(region, destination, bytes, guard, true); });
}

aigpuResult aigpuDrmRegionWrite(aigpuDrmRegion region, const void* source, size_t bytes, uint64_t guard) {
  return driver::call([&] { get<Region>(region)->write(source, bytes, guard); });
}

aigpuResult aigpuDrmRegionFill(aigpuDrmRegion region, const void* pattern, size_t width, uint64_t guard) {
  return driver::call([&] { get<Region>(region)->fill(pattern, width, guard); });
}

aigpuResult aigpuDrmRegionPrefetch(aigpuDrmRegion region, uint32_t domain) {
  return driver::call([&] { get<Region>(region)->prefetch(driver::domain(domain)); });
}

aigpuResult aigpuDrmRegionDiscard(aigpuDrmRegion region, uint64_t guard) {
  return driver::call([&] { get<Region>(region)->discard(guard); });
}

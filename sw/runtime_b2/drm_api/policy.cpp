// SPDX-License-Identifier: Apache-2.0
#include "policy.hpp"

namespace aigpu::b2::capi::driver {

std::optional<drm::Domain> preference(std::uint32_t value) {
  if (!value) {
    return {};
  }
  auto target = domain(value);
  require(target != drm::Domain::managed, Code::invalid_argument, "managed is not a resident domain");
  return target;
}

drm::Advice advice(const drm_aigpu_advice& value) {
  require(!value.reserved && !(value.flags & ~DRM_AIGPU_RETAIN),
          Code::invalid_argument, "invalid page advice flags");
  return {value.priority, preference(value.preferred), bool(value.flags & DRM_AIGPU_RETAIN)};
}

drm::Pressure pressure(const drm_aigpu_pressure& value, bool allow_preview) {
  const auto mask = DRM_AIGPU_TRIM_CLEAN | (allow_preview ? DRM_AIGPU_TRIM_DRY_RUN : 0);
  require(!value.reserved && !(value.flags & ~mask),
          Code::invalid_argument, "invalid trim pressure flags");
  return {value.limit, value.minimum, preference(value.domain),
          {value.priority, value.oldest_through, bool(value.flags & DRM_AIGPU_TRIM_CLEAN)}};
}

static drm::WorkingSet working_set(const drm_aigpu_service_policy& value) {
  const auto mask = DRM_AIGPU_SERVICE_CLEAN | DRM_AIGPU_SERVICE_EVICT | DRM_AIGPU_SERVICE_FALLBACK;
  require(!value.reserved && !(value.flags & ~mask),
          Code::invalid_argument, "invalid working-set flags");
  drm::WorkingSet policy;
  policy.domain = preference(value.domain);
  policy.fallback = value.flags & DRM_AIGPU_SERVICE_FALLBACK;
  bool clean = value.flags & DRM_AIGPU_SERVICE_CLEAN;
  if (value.flags & DRM_AIGPU_SERVICE_EVICT) {
    policy.eviction = drm::Reclaim{value.priority, value.oldest_through, clean};
  } else {
    require(!clean && !value.priority && !value.oldest_through,
            Code::invalid_argument, "eviction filters without eviction");
  }
  return policy;
}

} // namespace aigpu::b2::capi::driver

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;

aigpuResult aigpuDrmCacheEnable(aigpuDrmLease lease, const drm_aigpu_service_policy* policy) {
  return driver::call([&] {
    driver::cache(lease).enable(policy ? driver::working_set(*policy) : WorkingSet{});
  });
}

aigpuResult aigpuDrmCachePolicy(aigpuDrmLease lease, drm_aigpu_service_policy* policy) {
  return driver::query(policy, [&] {
    return impl::encode(driver::cache(lease).policy(), false);
  });
}

aigpuResult aigpuDrmCacheInfo(aigpuDrmLease lease, drm_aigpu_cache* info) {
  return driver::query(info, [&] { return driver::cache(lease).info(); });
}

aigpuResult aigpuDrmCacheStats(aigpuDrmLease lease, aigpuDrmCacheStatistics* stats) {
  return driver::query(stats, [&] {
    auto s = driver::cache(lease).statistics();
    return aigpuDrmCacheStatistics{s.committed, s.failed, s.assigned_bytes, s.evicted_bytes,
                                   s.restored_bytes, s.encoded_bytes, s.reclaimed_bytes,
                                   s.deviations, s.peak_pages};
  });
}

aigpuResult aigpuDrmCacheHistory(aigpuDrmLease lease, uint64_t after, aigpuDrmHistory* history) {
  return driver::object<ServiceHistory>(history, [&] { return driver::cache(lease).history(after); });
}

aigpuResult aigpuDrmHistoryGet(aigpuDrmHistory history, aigpuDrmHistoryInfo* info) {
  return driver::query(info, [&] {
    auto h = get<ServiceHistory>(history);
    return aigpuDrmHistoryInfo{h->cursor, h->lost, h->records.size(), h->saturated};
  });
}

aigpuResult aigpuDrmHistoryAt(aigpuDrmHistory history, size_t index, aigpuDrmServiceRecord* record) {
  return driver::query(record, [&] {
    auto h = get<ServiceHistory>(history);
    const auto& r = at(h->records, index);
    return aigpuDrmServiceRecord{r.sequence, r.ticket, r.object, r.offset, r.address,
                                 r.transfer_bytes, r.stored_bytes, r.released_bytes, r.access,
                                 r.requests, r.system, r.local, r.displaced, r.restored,
                                 r.deviations, r.status, r.automatic};
  });
}

aigpuResult aigpuDrmCacheService(aigpuDrmLease lease, const drm_aigpu_fault* receipt,
                                uint32_t preview, drm_aigpu_service* service) {
  return driver::query(service, [&] {
    auto cache = driver::cache(lease);
    return flag(preview) ? cache.preview(input(receipt)) : cache.service(input(receipt));
  });
}

aigpuResult aigpuDrmCacheTrim(aigpuDrmLease lease, const drm_aigpu_pressure* pressure,
                             drm_aigpu_trim* trim) {
  return driver::query(trim, [&] {
    auto cache = driver::cache(lease);
    auto options = driver::pressure(input(pressure), true);
    return (pressure->flags & DRM_AIGPU_TRIM_DRY_RUN) ? cache.preview(options) : cache.trim(options);
  });
}

aigpuResult aigpuDrmCacheAdvise(aigpuDrmLease lease, aigpuDrmRegion region,
                               const drm_aigpu_advice* advice, uint64_t guard) {
  return driver::call([&] {
    driver::cache(lease).advise(*get<Region>(region), driver::advice(input(advice)), guard);
  });
}

aigpuResult aigpuDrmCacheEvict(aigpuDrmLease lease, aigpuDrmRegion region, uint64_t guard,
                              ag_tier_progress* progress) {
  return driver::query(progress, [&] {
    return driver::cache(lease).evict(*get<Region>(region), guard);
  });
}

aigpuResult aigpuDrmCacheFill(aigpuDrmLease lease, aigpuDrmRegion region,
                             const void* pattern, size_t width, uint64_t guard) {
  return driver::call([&] {
    driver::cache(lease).fill(*get<Region>(region), pattern, width, guard);
  });
}

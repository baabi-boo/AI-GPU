/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_TIER_FIXTURE_H
#define AIGPU_TIER_FIXTURE_H

#include "memory_fixture.h"
#include <aigpu/tier.h>

static inline struct drm_aigpu_cache cache_info(struct arena arena) {
  struct drm_aigpu_cache info;

  CHECK(!ag_cache_info(&arena.endpoint, arena.context, &info));
  CHECK(!ag_mock_audit(arena.device));
  return info;
}

static inline struct drm_aigpu_advice advice(__u8 priority, __u8 preferred, __u32 flags) {
  const struct drm_aigpu_advice value = {
    .flags = flags,
    .priority = priority,
    .preferred = preferred,
  };

  return value;
}

static inline struct drm_aigpu_pressure pressure(__u32 limit) {
  const struct drm_aigpu_pressure value = {
    .priority = DRM_AIGPU_PRIORITY_MAX,
    .limit = limit,
  };

  return value;
}

static inline struct drm_aigpu_page page_info(struct arena arena, __u64 object, __u32 page) {
  struct drm_aigpu_page status;
  struct ag_tier_progress progress;

  CHECK(!ag_tier_pages(&arena.endpoint, arena.context, range(object, page * PAGE, 0),
                       1, &status, &progress));
  CHECK(progress.range.completed == PAGE && !progress.encoded_bytes && !progress.evicted_bytes);
  return status;
}

static inline void resident(struct arena arena, __u64 object, __u32 first, __u32 pages, __u32 domain) {
  struct ag_progress progress;

  CHECK(!ag_prefetch(&arena.endpoint, arena.context, range(object, first * PAGE, 0),
                     pages * PAGE, domain, &progress));
  CHECK(progress.completed == pages * PAGE);
}

static inline __u64 zero_or_fill(struct arena arena, __u64 object, __u32 first, __u32 pages,
                                __u32 value) {
  __u64 version = 0;

  CHECK(!ag_fill(&arena.endpoint, arena.context, range(object, first * PAGE, 0), &value,
                 sizeof(value), pages * PAGE, &version));
  CHECK(version != 0);
  return version;
}

#endif

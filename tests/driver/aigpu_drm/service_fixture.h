/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_TEST_SERVICE_FIXTURE_H
#define AIGPU_TEST_SERVICE_FIXTURE_H

#include "tier_fixture.h"
#include "queue_fixture.h"

#include <aigpu/service.h>

#define EVICT DRM_AIGPU_SERVICE_EVICT
#define FALLBACK DRM_AIGPU_SERVICE_FALLBACK
#define CLEAN DRM_AIGPU_SERVICE_CLEAN
#define PREVIEW DRM_AIGPU_SERVICE_DRY_RUN

static inline struct drm_aigpu_service_policy policy(__u32 flags) {
  struct drm_aigpu_service_policy result = {
    .flags = flags,
    .priority = flags & EVICT ? DRM_AIGPU_PRIORITY_MAX : 0,
  };

  return result;
}

static inline struct drm_aigpu_fault pending(struct arena arena) {
  struct drm_aigpu_fault fault;

  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(!ag_mock_audit(arena.device));
  return fault;
}

static inline void no_fault(struct arena arena) {
  struct drm_aigpu_fault fault;

  CHECK(ag_pending_fault(&arena.endpoint, arena.context, &fault) == -ENOENT);
  CHECK(!ag_mock_audit(arena.device));
}

static inline void evict(struct arena arena, __u64 object, __u32 first, __u32 count) {
  struct ag_tier_progress progress;

  CHECK(!ag_evict(&arena.endpoint, arena.context, range(object, first * PAGE, 0),
                  count * PAGE, &progress));
  CHECK(progress.evicted_bytes == count * PAGE);
}

static inline void set_advice(struct arena arena, __u64 object, __u32 page,
                              struct drm_aigpu_advice value) {
  struct ag_tier_progress progress;

  CHECK(!ag_advise(&arena.endpoint, arena.context, range(object, page * PAGE, 0),
                   PAGE, value, &progress));
  CHECK(progress.range.completed == PAGE);
}

#endif

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

struct ag_supply {
  struct ag_eviction list;
  struct drm_aigpu_victim victims[DRM_AIGPU_SERVICE_PAGES];
  __u32 taken;
};

/* This is available reservation before eviction. It can exceed the
 * number of pages that fit globally when both domains have free space. */
static void ag_headroom(const struct ag_space *space, struct drm_aigpu_headroom *free) {
  const struct ag_device *device = space->file->device;
  const struct drm_aigpu_reservation *quota = &space->context->reservation;
  __u64 shared = AG_DEVICE_LIMIT - device->resident_bytes;
  __u64 private_free = AG_RESIDENT_LIMIT - space->system - space->local;

  free->system_bytes = quota->system_bytes - space->system;
  free->local_bytes = 0;
  if (device->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL) {
    free->local_bytes = quota->local_bytes - space->local;
  }
  free->total_bytes = shared < private_free ? shared : private_free;
  if (free->total_bytes > DRM_AIGPU_SERVICE_PAGES * DRM_AIGPU_PAGE_BYTES) {
    free->total_bytes = DRM_AIGPU_SERVICE_PAGES * DRM_AIGPU_PAGE_BYTES;
  }
  free->eligible_local = 0;
  free->eligible_system = 0;
}

static int ag_supplies(struct ag_space *space, const struct ag_service_work *work,
                       struct drm_aigpu_service *service, struct ag_supply *system,
                       struct ag_supply *local) {
  const struct drm_aigpu_service_policy *policy = &service->policy;
  struct drm_aigpu_pressure pressure = {
    .oldest_through = policy->oldest_through,
    .priority = policy->priority,
    .domain = DRM_AIGPU_DOMAIN_SYSTEM,
    .limit = DRM_AIGPU_SERVICE_PAGES,
  };
  int rc;

  if (!(policy->flags & DRM_AIGPU_SERVICE_EVICT)) {
    return 0;
  }
  if (policy->flags & DRM_AIGPU_SERVICE_CLEAN) {
    pressure.flags = DRM_AIGPU_TRIM_CLEAN;
  }
  rc = ag_choose_victims(space, &pressure, system->victims, &system->list,
                         &service->free.eligible_system, work->working_set, service->requests);
  if (rc) {
    return rc;
  }
  pressure.domain = DRM_AIGPU_DOMAIN_LOCAL;
  return ag_choose_victims(space, &pressure, local->victims, &local->list,
                           &service->free.eligible_local, work->working_set, service->requests);
}

/* Draw a sorted subsequence from two per-domain lists. Honor both
 * mandatory domain counts; spend any shared shortfall on the earliest
 * remaining candidate regardless of domain. */
static int ag_merge_victims(const struct ag_balance *balance, struct ag_supply *system,
                            struct ag_supply *local, struct ag_eviction *selection,
                            struct drm_aigpu_victim *victims) {
  __u32 need_system = balance->take_system;
  __u32 need_local = balance->take_local;
  __u32 i;

  for (i = 0; i < balance->evictions; ++i) {
    __u32 remaining = balance->evictions - i;
    bool flexible = remaining > need_system + need_local;
    bool allow_system = (flexible || need_system) && system->taken < system->list.count;
    bool allow_local = (flexible || need_local) && local->taken < local->list.count;
    struct ag_supply *next;

    if (!allow_system && !allow_local) {
      return -EUCLEAN;
    }
    if (allow_system && (!allow_local || ag_victim_before(&system->victims[system->taken],
                                                          &local->victims[local->taken]))) {
      next = system;
      if (need_system) {
        --need_system;
      }
    } else {
      next = local;
      if (need_local) {
        --need_local;
      }
    }
    victims[i] = next->victims[next->taken];
    selection->candidates[i] = next->list.candidates[next->taken];
    ++next->taken;
  }
  selection->count = balance->evictions;
  return 0;
}

int ag_service_plan(struct ag_space *space, struct drm_aigpu_service *service,
                    struct ag_service_work *work) {
  struct ag_balance balance;
  struct ag_supply *supply;
  int rc;

  if (service->policy.domain == DRM_AIGPU_DOMAIN_LOCAL
      && !(space->file->device->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL)
      && !(service->policy.flags & DRM_AIGPU_SERVICE_FALLBACK)) {
    return -EOPNOTSUPP;
  }
  ag_headroom(space, &service->free);
  memset(service->victims, 0, sizeof(service->victims));
  supply = ag_zeroed(2 * sizeof(*supply));
  if (!supply) {
    return -ENOMEM;
  }
  rc = ag_supplies(space, work, service, &supply[0], &supply[1]);
  if (!rc) {
    rc = ag_assign_pages(service, &balance);
  }
  if (!rc) {
    rc = ag_merge_victims(&balance, &supply[0], &supply[1], &work->selection, service->victims);
  }
  ag_delete(supply);
  return rc;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static void ag_release_staged(struct ag_service_work *work, __u32 count) {
  __u32 i;

  for (i = 0; i < count; ++i) {
    if (work->prepared[i].owner) {
      ag_storage_release(&work->prepared[i]);
    }
  }
}

static int ag_prepare_service(struct ag_space *space, struct drm_aigpu_service *service,
                              struct ag_service_work *work) {
  struct ag_device *device = space->file->device;
  __u32 i;
  int rc;

  for (i = 0; i < service->requests; ++i) {
    const struct ag_page *page = work->working_set[i];

    if (page->domain) {
      continue;
    }
    rc = ag_storage_create(device, service->demand[i].target, DRM_AIGPU_PAGE_BYTES,
                           &work->prepared[i]);
    if (rc) {
      return rc;
    }
    if (page->saved) {
      rc = ag_snapshot_decode(page->saved, work->prepared[i].data);
      if (rc) {
        return rc;
      }
    }
  }
  rc = ag_stage_eviction(space, &work->selection, service->restored_bytes,
                         service->reclaimed_bytes);
  if (rc) {
    return rc;
  }
  service->evicted_bytes = service->displaced * DRM_AIGPU_PAGE_BYTES;
  service->encoded_bytes = work->selection.encoded;
  for (i = 0; i < service->displaced; ++i) {
    service->victims[i].encoded = work->selection.candidates[i].snapshot->bytes;
  }
  return 0;
}

/* Release the restored backing before charging new compressed bytes.
 * Retire displaced pages before charging new resident allocations.
 * No fallible operations occur after this commit begins. */
static void ag_commit_service(struct ag_space *space, const struct drm_aigpu_service *service,
                              struct ag_service_work *work) {
  __u32 i;

  for (i = 0; i < service->requests; ++i) {
    struct ag_page *page = work->working_set[i];

    if (page->saved) {
      ag_drop_saved(space, page, true);
    }
  }
  ag_commit_eviction(space, &work->selection);
  for (i = 0; i < service->requests; ++i) {
    struct ag_page *page = work->working_set[i];

    if (page->domain) {
      continue;
    }
    page->domain = service->demand[i].target;
    page->storage = work->prepared[i];
  }
  space->system += service->assigned_system * DRM_AIGPU_PAGE_BYTES;
  space->local += service->assigned_local * DRM_AIGPU_PAGE_BYTES;
  space->file->device->resident_bytes +=
      (service->assigned_system + service->assigned_local) * DRM_AIGPU_PAGE_BYTES;
  ag_complete_fault(space, true);
}

int ag_service_command(struct ag_file *file, struct drm_aigpu_service *request) {
  struct ag_service_work *work;
  struct ag_space *space;
  int rc;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_SERVICE)) {
    return -EOPNOTSUPP;
  }
  if (!request->ticket || !ag_policy_valid(&request->policy)) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (space->fault.ticket != request->ticket) {
    return -ESTALE;
  }
  work = ag_zeroed(sizeof(*work));
  if (!work) {
    return -ENOMEM;
  }
  request->stamp = space->cache.stamp;
  rc = ag_describe_transfer(space, request, work);
  if (!rc) {
    rc = ag_service_plan(space, request, work);
  }
  if (!rc) {
    rc = ag_prepare_service(space, request, work);
  }
  if (!rc && !(request->policy.flags & DRM_AIGPU_SERVICE_DRY_RUN)) {
    ag_commit_service(space, request, work);
  } else {
    ag_release_staged(work, request->requests);
    ag_rollback_eviction(&work->selection);
  }
  ag_delete(work);
  return rc;
}

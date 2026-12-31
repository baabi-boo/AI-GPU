// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static int ag_collect_page(struct drm_aigpu_service *service, struct ag_service_work *work,
                           const struct ag_object *object, __u64 offset, __u32 access) {
  struct drm_aigpu_demand *request;
  struct ag_page *page;
  __u32 i;

  if ((access & DRM_AIGPU_ACCESS_WRITE) && object->version == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  if (!object->pages) {
    return 0;
  }
  page = &object->pages[offset / DRM_AIGPU_PAGE_BYTES];
  for (i = 0; i < service->requests; ++i) {
    if (work->working_set[i] == page) {
      service->demand[i].access |= access;
      return 0;
    }
  }
  if (service->requests == DRM_AIGPU_SERVICE_PAGES) {
    return -E2BIG;
  }
  work->working_set[i] = page;
  request = &service->demand[i];
  request->range.object = object->handle;
  request->range.offset = offset - offset % DRM_AIGPU_PAGE_BYTES;
  request->range.version = object->version;
  request->access = access;
  ag_page_receipt(page, &request->before);
  if (request->before.saved) {
    service->restored_bytes += DRM_AIGPU_PAGE_BYTES;
    service->reclaimed_bytes += request->before.encoded;
  }
  ++service->requests;
  return 0;
}

/* Repeat all permission, mapping and version checks. The original
 * transfer may have stopped before even inspecting its destination.
 * Never set access bits or replace the first outstanding ticket. */
static int ag_collect_span(struct ag_space *space, struct drm_aigpu_service *service,
                           struct ag_service_work *work, const struct drm_aigpu_range *range,
                           __u32 access) {
  struct ag_object *direct = NULL;
  __u64 remaining = service->transfer_bytes;
  __u64 cursor = range->offset;
  int rc;

  if (range->object) {
    rc = ag_object_path(space, range, remaining, access, &direct);
    if (rc) {
      return rc;
    }
  } else {
    if ((range->version && range->version != space->revision)
        || service->revision != space->revision) {
      return -ESTALE;
    }
    if (!ag_user_range(cursor, remaining)) {
      return -EFAULT;
    }
  }
  while (remaining) {
    __u64 bytes = DRM_AIGPU_PAGE_BYTES - cursor % DRM_AIGPU_PAGE_BYTES;

    if (direct) {
      rc = ag_collect_page(service, work, direct, cursor, access);
    } else {
      struct ag_walk walk;

      rc = ag_walk_page(space, cursor, access, &walk);
      if (!rc) {
        rc = ag_collect_page(service, work, walk.object, walk.offset, access);
      }
    }
    if (rc) {
      return rc;
    }
    if (remaining <= bytes) {
      break;
    }
    cursor += bytes;
    remaining -= bytes;
  }
  return 0;
}

int ag_describe_transfer(struct ag_space *space, struct drm_aigpu_service *service,
                         struct ag_service_work *work) {
  const struct ag_fault *fault = &space->fault;
  const struct ag_fault_work *record = &fault->work;
  __u32 i;
  int rc;

  if (record->bytes > DRM_AIGPU_SERVICE_BYTES) {
    return -E2BIG;
  }
  service->revision = record->revision;
  service->operation = record->operation;
  service->transfer_bytes = record->bytes;
  service->requests = 0;
  service->restored_bytes = 0;
  service->reclaimed_bytes = 0;
  memset(service->demand, 0, sizeof(service->demand));
  if (record->operation == DRM_AIGPU_TRANSFER_DOWNLOAD
      || record->operation == DRM_AIGPU_TRANSFER_COPY) {
    rc = ag_collect_span(space, service, work, &record->source, DRM_AIGPU_ACCESS_READ);
    if (rc) {
      return rc;
    }
  }
  if (record->operation != DRM_AIGPU_TRANSFER_DOWNLOAD) {
    rc = ag_collect_span(space, service, work, &record->destination, DRM_AIGPU_ACCESS_WRITE);
    if (rc) {
      return rc;
    }
  }
  for (i = 0; i < service->requests; ++i) {
    const struct drm_aigpu_demand *page = &service->demand[i];

    if (page->range.object == fault->object && page->range.offset == fault->offset
        && !page->before.domain && (page->access & fault->access)) {
      return 0;
    }
  }
  return -EUCLEAN;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static int ag_tier_validate(const struct ag_device *device, const struct drm_aigpu_tier *request) {
  const struct drm_aigpu_advice *advice = &request->advice;

  if (!(device->capabilities & DRM_AIGPU_CAP_TIER)) {
    return -EOPNOTSUPP;
  }
  if (!request->range.object || !request->count || request->count > DRM_AIGPU_TIER_PAGES
      || !ag_page_aligned(request->range.offset) || request->operation > DRM_AIGPU_TIER_EVICT
      || !ag_advice_valid(advice)) {
    return -EINVAL;
  }
  if (request->operation != DRM_AIGPU_TIER_ADVISE
      && (advice->flags || advice->priority || advice->preferred)) {
    return -EINVAL;
  }
  if (advice->preferred == DRM_AIGPU_DOMAIN_LOCAL
      && !(device->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL)) {
    return -EOPNOTSUPP;
  }
  return 0;
}

static int ag_evict_pages(struct ag_space *space, struct ag_page *pages,
                          struct drm_aigpu_tier *request) {
  struct ag_eviction *selection = ag_zeroed(sizeof(*selection));
  __u32 i;
  int rc;

  if (!selection) {
    return -ENOMEM;
  }
  for (i = 0; i < request->count; ++i) {
    if (!pages[i].domain) {
      continue;
    }
    if (pages[i].advice.flags & DRM_AIGPU_RETAIN) {
      ag_delete(selection);
      return -EBUSY;
    }
    request->evicted |= 1ULL << i;
    selection->candidates[selection->count++].page = &pages[i];
  }
  rc = ag_stage_eviction(space, selection, 0, 0);
  if (!rc) {
    ag_commit_eviction(space, selection);
    request->evicted_bytes = selection->count * DRM_AIGPU_PAGE_BYTES;
    request->encoded_bytes = selection->encoded;
  }
  ag_delete(selection);
  return rc;
}

int ag_tier_command(struct ag_file *file, struct drm_aigpu_tier *request) {
  struct ag_object *object;
  struct ag_space *space;
  struct ag_page *pages;
  __u32 i;
  int rc = ag_tier_validate(file->device, request);

  if (rc) {
    return rc;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  object = ag_object_find(space, request->range.object);
  if (!object) {
    return -ENOENT;
  }
  if (!object->pages) {
    return -EINVAL;
  }
  if (!ag_range_valid(request->range.offset, request->count * DRM_AIGPU_PAGE_BYTES,
                      object->bytes)) {
    return -ERANGE;
  }
  if (request->range.version && request->range.version != object->version) {
    return -ESTALE;
  }
  pages = &object->pages[request->range.offset / DRM_AIGPU_PAGE_BYTES];
  request->evicted = 0;
  request->evicted_bytes = 0;
  request->encoded_bytes = 0;
  if (request->operation == DRM_AIGPU_TIER_EVICT) {
    rc = ag_evict_pages(space, pages, request);
    if (rc) {
      return rc;
    }
  } else if (request->operation == DRM_AIGPU_TIER_ADVISE) {
    for (i = 0; i < request->count; ++i) {
      pages[i].advice = request->advice;
    }
  }
  request->stamp = space->cache.stamp;
  request->range.version = object->version;
  memset(request->pages, 0, sizeof(request->pages));
  for (i = 0; i < request->count; ++i) {
    ag_page_receipt(&pages[i], &request->pages[i]);
  }
  return 0;
}

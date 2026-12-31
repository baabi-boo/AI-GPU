// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

void ag_drop_saved(struct ag_space *space, struct ag_page *page, bool restored) {
  struct ag_device *device = space->file->device;
  struct ag_cache_state *cache = &space->cache;
  struct ag_saved *saved = page->saved;
  __u64 *counter = restored ? &cache->restored_bytes : &cache->discarded_bytes;

  cache->saved_bytes -= DRM_AIGPU_PAGE_BYTES;
  device->saved_bytes -= DRM_AIGPU_PAGE_BYTES;
  cache->encoded_bytes -= saved->bytes;
  device->encoded_bytes -= saved->bytes;
  *counter = ag_saturate_add(*counter, DRM_AIGPU_PAGE_BYTES);
  page->saved = NULL;
  ag_delete(saved);
}

void ag_page_receipt(const struct ag_page *page, struct drm_aigpu_page *receipt) {
  receipt->stamp = page->stamp;
  receipt->advice = page->advice;
  receipt->domain = page->domain;
  receipt->marks = page->marks;
  receipt->saved = page->saved != NULL;
  receipt->encoded = page->saved ? page->saved->bytes : 0;
  receipt->reserved = 0;
}

void ag_rollback_eviction(struct ag_eviction *selection) {
  __u32 i;

  for (i = 0; i < selection->count; ++i) {
    ag_delete(selection->candidates[i].snapshot);
    selection->candidates[i].snapshot = NULL;
  }
  selection->encoded = 0;
}

/* The device lock pins all candidates until commit or rollback. Check
 * both logical and payload budgets. This bounds even all-zero pages. */
int ag_stage_eviction(struct ag_space *space, struct ag_eviction *selection,
                      __u64 restored, __u64 reclaimed) {
  const struct ag_device *device = space->file->device;
  const struct ag_cache_state *cache = &space->cache;
  __u64 bytes = selection->count * DRM_AIGPU_PAGE_BYTES;
  __u32 i;

  if (restored > cache->saved_bytes || reclaimed > cache->encoded_bytes
      || restored > device->saved_bytes || reclaimed > device->encoded_bytes) {
    return -EUCLEAN;
  }
  if (cache->saved_bytes - restored + bytes > AG_SAVED_LIMIT
      || device->saved_bytes - restored + bytes > AG_SAVED_DEVICE_LIMIT) {
    return -ENOSPC;
  }
  for (i = 0; i < selection->count; ++i) {
    struct ag_candidate *candidate = &selection->candidates[i];
    int rc = ag_snapshot_encode(candidate->page->storage.data, &candidate->snapshot);

    if (rc) {
      ag_rollback_eviction(selection);
      return rc;
    }
    selection->encoded += candidate->snapshot->bytes;
    if (cache->encoded_bytes - reclaimed + selection->encoded > AG_ENCODED_LIMIT
        || device->encoded_bytes - reclaimed + selection->encoded > AG_ENCODED_DEVICE_LIMIT) {
      ag_rollback_eviction(selection);
      return -ENOSPC;
    }
  }
  return 0;
}

void ag_commit_eviction(struct ag_space *space, struct ag_eviction *selection) {
  struct ag_device *device = space->file->device;
  struct ag_cache_state *cache = &space->cache;
  __u64 bytes = selection->count * DRM_AIGPU_PAGE_BYTES;
  __u32 i;

  for (i = 0; i < selection->count; ++i) {
    struct ag_candidate *candidate = &selection->candidates[i];

    ag_release_resident(space, candidate->page);
    candidate->page->saved = candidate->snapshot;
    candidate->snapshot = NULL;
  }
  cache->saved_bytes += bytes;
  device->saved_bytes += bytes;
  cache->encoded_bytes += selection->encoded;
  device->encoded_bytes += selection->encoded;
  cache->evicted_bytes = ag_saturate_add(cache->evicted_bytes, bytes);
  cache->total_encoded = ag_saturate_add(cache->total_encoded, selection->encoded);
}

static void ag_count_resident(const struct ag_object *object, struct drm_aigpu_cache *request) {
  __u32 i;

  for (i = 0; i < object->bytes / DRM_AIGPU_PAGE_BYTES; ++i) {
    const struct ag_page *page = &object->pages[i];

    if (!page->domain) {
      continue;
    }
    if (page->domain == DRM_AIGPU_DOMAIN_LOCAL) {
      request->resident_local += DRM_AIGPU_PAGE_BYTES;
    } else {
      request->resident_system += DRM_AIGPU_PAGE_BYTES;
    }
    if (page->advice.flags & DRM_AIGPU_RETAIN) {
      request->retained_bytes += DRM_AIGPU_PAGE_BYTES;
    }
  }
}

int ag_cache_command(struct ag_file *file, struct drm_aigpu_cache *request) {
  struct ag_space *space;
  __u32 i;
  int rc;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_TIER)) {
    return -EOPNOTSUPP;
  }
  if (request->reserved) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  request->saved_limit = AG_SAVED_LIMIT;
  request->encoded_limit = AG_ENCODED_LIMIT;
  request->stamp = space->cache.stamp;
  request->saved_bytes = space->cache.saved_bytes;
  request->encoded_bytes = space->cache.encoded_bytes;
  request->evicted_bytes = space->cache.evicted_bytes;
  request->restored_bytes = space->cache.restored_bytes;
  request->discarded_bytes = space->cache.discarded_bytes;
  request->total_encoded = space->cache.total_encoded;
  request->resident_system = 0;
  request->resident_local = 0;
  request->retained_bytes = 0;
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    const struct ag_object *object = space->objects[i];

    if (object && object->pages) {
      ag_count_resident(object, request);
    }
  }
  return 0;
}

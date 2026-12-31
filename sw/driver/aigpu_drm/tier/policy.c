// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

/* Keep a bounded ordered prefix while scanning the managed objects.
 * This visits at most AG_MANAGED_LIMIT / DRM_AIGPU_PAGE_BYTES entries
 * and never allocates workspace proportional to the managed space. */
static void ag_consider_page(struct drm_aigpu_victim *victims, struct ag_eviction *selection,
                             __u32 limit, const struct drm_aigpu_victim *record,
                             struct ag_page *page) {
  __u32 position = selection->count;

  if (position == limit && !ag_victim_before(record, &victims[position - 1])) {
    return;
  }
  if (position == limit) {
    --position;
  } else {
    ++selection->count;
  }
  while (position && ag_victim_before(record, &victims[position - 1])) {
    victims[position] = victims[position - 1];
    selection->candidates[position] = selection->candidates[position - 1];
    --position;
  }
  victims[position] = *record;
  selection->candidates[position].page = page;
}

static bool ag_excludes_page(struct ag_page *page, struct ag_page *const *exclude, __u32 count) {
  __u32 i;

  for (i = 0; i < count; ++i) {
    if (page == exclude[i]) {
      return true;
    }
  }
  return false;
}

int ag_choose_victims(struct ag_space *space, const struct drm_aigpu_pressure *pressure,
                      struct drm_aigpu_victim *victims, struct ag_eviction *selection,
                      __u32 *eligible, struct ag_page *const *exclude, __u32 excluded) {
  __u32 i;

  *eligible = 0;
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    struct ag_object *object = space->objects[i];
    struct drm_aigpu_victim record = {0};
    __u32 index;

    if (!object || !object->pages) {
      continue;
    }
    record.range.object = object->handle;
    record.range.version = object->version;
    for (index = 0; index < object->bytes / DRM_AIGPU_PAGE_BYTES; ++index) {
      struct ag_page *page = &object->pages[index];

      if (!page->domain || ag_excludes_page(page, exclude, excluded)) {
        continue;
      }
      ag_page_receipt(page, &record.before);
      if (!ag_victim_allowed(pressure, &record.before)) {
        continue;
      }
      ++*eligible;
      record.range.offset = index * DRM_AIGPU_PAGE_BYTES;
      ag_consider_page(victims, selection, pressure->limit, &record, page);
    }
  }
  return selection->count >= pressure->minimum ? 0 : -ENOSPC;
}

int ag_trim_command(struct ag_file *file, struct drm_aigpu_trim *request) {
  struct ag_eviction *selection;
  struct ag_space *space;
  __u32 i;
  int rc;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_TIER)) {
    return -EOPNOTSUPP;
  }
  if (!ag_pressure_valid(&request->pressure)) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  selection = ag_zeroed(sizeof(*selection));
  if (!selection) {
    return -ENOMEM;
  }
  memset(request->victims, 0, sizeof(request->victims));
  rc = ag_choose_victims(space, &request->pressure, request->victims, selection,
                         &request->eligible, NULL, 0);
  if (!rc) {
    rc = ag_stage_eviction(space, selection, 0, 0);
  }
  if (!rc) {
    request->stamp = space->cache.stamp;
    request->count = selection->count;
    request->encoded_bytes = selection->encoded;
    for (i = 0; i < selection->count; ++i) {
      request->victims[i].encoded = selection->candidates[i].snapshot->bytes;
    }
    if (request->pressure.flags & DRM_AIGPU_TRIM_DRY_RUN) {
      ag_rollback_eviction(selection);
    } else {
      ag_commit_eviction(space, selection);
    }
  }
  ag_delete(selection);
  return rc;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static bool ag_valid_counters(const struct ag_cache_state *cache) {
  const __u64 evicted = cache->evicted_bytes;
  const __u64 restored = cache->restored_bytes;
  const __u64 discarded = cache->discarded_bytes;

  if (cache->saved_bytes > AG_SAVED_LIMIT || cache->encoded_bytes > AG_ENCODED_LIMIT
      || cache->total_encoded < cache->encoded_bytes || cache->total_encoded > evicted) {
    return false;
  }
  if (evicted != AG_MAX_U64) {
    if (!ag_page_aligned(evicted) || !ag_page_aligned(restored) || !ag_page_aligned(discarded)
        || restored > evicted || discarded > evicted - restored
        || cache->saved_bytes != evicted - restored - discarded) {
      return false;
    }
  }
  return true;
}

bool ag_cache_valid(const struct ag_space *space) {
  const struct ag_cache_state *cache = &space->cache;
  __u64 saved = 0, encoded = 0;
  __u32 i;

  if (!ag_valid_counters(cache)) {
    return false;
  }
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    const struct ag_object *object = space->objects[i];
    __u32 j;

    if (!object || !object->pages) {
      continue;
    }
    for (j = 0; j < object->bytes / DRM_AIGPU_PAGE_BYTES; ++j) {
      const struct ag_page *page = &object->pages[j];

      if (page->stamp > cache->stamp || (page->marks && !page->stamp)
          || (!page->domain && !page->saved && page->stamp) || !ag_advice_valid(&page->advice)) {
        return false;
      }
      if (page->saved) {
        if (page->domain || !ag_snapshot_valid(page->saved)) {
          return false;
        }
        saved += DRM_AIGPU_PAGE_BYTES;
        encoded += page->saved->bytes;
      }
    }
  }
  return saved == cache->saved_bytes && encoded == cache->encoded_bytes;
}

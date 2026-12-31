// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/tier.h>
#include <stdbool.h>
#include <stdint.h>
#include "../tier/rules.h"

// A literal consumes 64 bytes. The remainder needs that many repeats
// of four bytes, with any unused logical lines represented as zero.
static bool ag_possible_volume(__u64 logical, __u64 bytes) {
  return !(bytes % 4) && bytes / 64 + bytes % 64 / 4 <= logical / 64;
}

static bool ag_valid_totals(const struct drm_aigpu_cache *cache) {
  const __u64 evicted = cache->evicted_bytes;
  const __u64 restored = cache->restored_bytes;
  const __u64 discarded = cache->discarded_bytes;

  if (cache->total_encoded < cache->encoded_bytes || cache->total_encoded > evicted) {
    return false;
  }
  if (evicted != UINT64_MAX) {
    if (evicted % DRM_AIGPU_PAGE_BYTES || restored > evicted || discarded > evicted - restored
        || cache->saved_bytes != evicted - restored - discarded
        || !ag_possible_volume(evicted - cache->saved_bytes,
                               cache->total_encoded - cache->encoded_bytes)) {
      return false;
    }
  }
  return (restored == UINT64_MAX || !(restored % DRM_AIGPU_PAGE_BYTES))
      && (discarded == UINT64_MAX || !(discarded % DRM_AIGPU_PAGE_BYTES))
      && (cache->total_encoded == UINT64_MAX || !(cache->total_encoded % 4));
}

int ag_cache_info(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_cache *out) {
  struct drm_aigpu_cache info = { .context = context };
  int rc;

  if (!out || !context) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_CACHE, &info, sizeof(info));
  if (rc) {
    return rc;
  }
  if (info.context != context || info.reserved || !info.saved_limit || !info.encoded_limit
      || info.saved_limit % DRM_AIGPU_PAGE_BYTES || info.saved_bytes % DRM_AIGPU_PAGE_BYTES
      || !ag_possible_volume(info.saved_bytes, info.encoded_bytes)
      || info.saved_bytes > info.saved_limit || info.encoded_bytes > info.encoded_limit
      || info.resident_local % DRM_AIGPU_PAGE_BYTES || info.resident_system % DRM_AIGPU_PAGE_BYTES
      || info.retained_bytes % DRM_AIGPU_PAGE_BYTES
      || info.resident_local > UINT64_MAX - info.resident_system
      || info.retained_bytes > info.resident_local + info.resident_system || !ag_valid_totals(&info)) {
    return -EPROTO;
  }
  *out = info;
  return 0;
}

static bool ag_valid_victims(const struct drm_aigpu_trim *reply) {
  static const struct drm_aigpu_victim zero = {0};
  const struct drm_aigpu_pressure *pressure = &reply->pressure;
  __u64 bytes = 0;
  __u32 i;

  if (reply->count < pressure->minimum || reply->count > pressure->limit
      || reply->count > reply->eligible
      || (reply->count < pressure->limit && reply->eligible != reply->count)) {
    return false;
  }
  for (i = 0; i < reply->count; ++i) {
    const struct drm_aigpu_victim *victim = &reply->victims[i];
    const struct drm_aigpu_range *range = &victim->range;
    __u32 j;

    if (!range->object || !range->version || range->offset % DRM_AIGPU_PAGE_BYTES
        || range->offset > UINT64_MAX - DRM_AIGPU_PAGE_BYTES || victim->reserved
        || !ag_receipt_valid(&victim->before, reply->stamp)
        || !ag_victim_allowed(pressure, &victim->before) || !ag_encoding_size(victim->encoded)
        || (i && !ag_victim_before(victim - 1, victim))) {
      return false;
    }
    for (j = 0; j < i; ++j) {
      const struct drm_aigpu_range *other = &reply->victims[j].range;

      if (other->object == range->object
          && (other->offset == range->offset || other->version != range->version)) {
        return false;
      }
    }
    bytes += victim->encoded;
  }
  for (; i < DRM_AIGPU_TRIM_PAGES; ++i) {
    if (memcmp(&reply->victims[i], &zero, sizeof(zero))) {
      return false;
    }
  }
  return bytes == reply->encoded_bytes;
}

int ag_trim(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_pressure pressure,
            struct drm_aigpu_trim *out) {
  struct drm_aigpu_trim request = {
    .context = context,
    .pressure = pressure,
  };
  int rc;

  if (!context || !out || !ag_pressure_valid(&pressure)) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_TRIM, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != context || memcmp(&request.pressure, &pressure, sizeof(pressure))
      || !ag_valid_victims(&request)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

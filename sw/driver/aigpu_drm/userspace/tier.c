// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/tier.h>
#include <stdbool.h>
#include <stdint.h>
#include "../tier/rules.h"

static bool ag_valid_tier_reply(const struct drm_aigpu_tier *reply, __u64 context,
                                const struct drm_aigpu_range *range, __u32 operation,
                                const struct drm_aigpu_advice *advice, __u32 count) {
  static const struct drm_aigpu_page zero = {0};
  __u64 evicted = 0, encoded = 0;
  __u32 i;

  if (reply->context != context || reply->count != count || reply->operation != operation
      || reply->range.object != range->object || reply->range.version != range->version
      || reply->range.offset != range->offset || memcmp(&reply->advice, advice, sizeof(*advice))) {
    return false;
  }
  if (count < 64 && (reply->evicted >> count)) {
    return false;
  }
  for (i = 0; i < count; ++i) {
    const struct drm_aigpu_page *page = &reply->pages[i];

    if (!ag_receipt_valid(page, reply->stamp)
        || (operation == DRM_AIGPU_TIER_EVICT && page->domain)
        || (operation == DRM_AIGPU_TIER_ADVISE && memcmp(&page->advice, advice, sizeof(*advice)))) {
      return false;
    }
    if (reply->evicted & (1ULL << i)) {
      if (operation != DRM_AIGPU_TIER_EVICT || !page->saved
          || (page->advice.flags & DRM_AIGPU_RETAIN)) {
        return false;
      }
      evicted += DRM_AIGPU_PAGE_BYTES;
      encoded += page->encoded;
    }
  }
  for (; i < DRM_AIGPU_TIER_PAGES; ++i) {
    if (memcmp(&reply->pages[i], &zero, sizeof(zero))) {
      return false;
    }
  }
  return reply->evicted_bytes == evicted && reply->encoded_bytes == encoded;
}

static int ag_tier_batches(const struct ag_endpoint *endpoint, __u64 context,
                           struct drm_aigpu_range range, __u64 bytes, __u32 operation,
                           const struct drm_aigpu_advice advice, struct drm_aigpu_page *pages,
                           struct ag_tier_progress *progress) {
  const __u64 limit = DRM_AIGPU_PAGE_BYTES * DRM_AIGPU_TIER_PAGES;
  struct drm_aigpu_bo object;
  __u64 stamp = 0;
  int rc;

  if (!progress) {
    return -EINVAL;
  }
  *progress = (struct ag_tier_progress){0};
  if (!range.object || !bytes || range.offset % DRM_AIGPU_PAGE_BYTES
      || bytes % DRM_AIGPU_PAGE_BYTES || !ag_advice_valid(&advice)) {
    return -EINVAL;
  }
  rc = ag_buffer_info(endpoint, context, range.object, &object);
  if (rc) {
    return rc;
  }
  if (object.domain != DRM_AIGPU_DOMAIN_MANAGED) {
    return -EINVAL;
  }
  if (range.offset >= object.bytes || bytes > object.bytes - range.offset) {
    return -ERANGE;
  }
  if (range.version && range.version != object.version) {
    return -ESTALE;
  }
  range.version = object.version;
  progress->range.version = range.version;
  while (bytes) {
    __u64 batch = bytes < limit ? bytes : limit;
    __u32 count = batch / DRM_AIGPU_PAGE_BYTES;
    struct drm_aigpu_tier request = {
      .context = context,
      .range = range,
      .operation = operation,
      .count = count,
      .advice = advice,
    };

    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_TIER, &request, sizeof(request));
    if (rc) {
      return rc;
    }
    if (request.stamp < stamp
        || !ag_valid_tier_reply(&request, context, &range, operation, &advice, count)) {
      return -EPROTO;
    }
    if (pages) {
      memcpy(pages, request.pages, count * sizeof(*pages));
      pages += count;
    }
    stamp = request.stamp;
    progress->range.completed += batch;
    progress->evicted_bytes += request.evicted_bytes;
    progress->encoded_bytes += request.encoded_bytes;
    range.offset += batch;
    bytes -= batch;
  }
  return 0;
}

int ag_tier_pages(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                  size_t count, struct drm_aigpu_page *pages, struct ag_tier_progress *progress) {
  const struct drm_aigpu_advice empty = {0};

  if (progress) {
    *progress = (struct ag_tier_progress){0};
  }
  if (!pages || count > PTRDIFF_MAX / sizeof(*pages)) {
    return -EINVAL;
  }
#if SIZE_MAX > UINT64_MAX / DRM_AIGPU_PAGE_BYTES
  if (count > UINT64_MAX / DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
#endif
  return ag_tier_batches(endpoint, context, range, (__u64)count * DRM_AIGPU_PAGE_BYTES,
                         DRM_AIGPU_TIER_GET, empty, pages, progress);
}

int ag_advise(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
              __u64 bytes, struct drm_aigpu_advice advice, struct ag_tier_progress *progress) {
  return ag_tier_batches(endpoint, context, range, bytes, DRM_AIGPU_TIER_ADVISE,
                         advice, NULL, progress);
}

int ag_evict(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
             __u64 bytes, struct ag_tier_progress *progress) {
  const struct drm_aigpu_advice empty = {0};

  return ag_tier_batches(endpoint, context, range, bytes, DRM_AIGPU_TIER_EVICT,
                         empty, NULL, progress);
}

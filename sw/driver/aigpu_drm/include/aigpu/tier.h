/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_TIER_CLIENT_H
#define AIGPU_TIER_CLIENT_H

#include <aigpu/memory.h>
#include <uapi/drm/aigpu_tier.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The multi-batch APIs advance only past fully checked replies. If
 * the last reply was malformed, its actual effect is not known. */
struct ag_tier_progress {
  struct ag_progress range;
  __u64 evicted_bytes;
  __u64 encoded_bytes;
};

int ag_cache_info(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_cache *out);
int ag_tier_pages(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                  size_t count, struct drm_aigpu_page *pages, struct ag_tier_progress *progress);
int ag_advise(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
              __u64 bytes, struct drm_aigpu_advice advice, struct ag_tier_progress *progress);
int ag_evict(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
             __u64 bytes, struct ag_tier_progress *progress);
int ag_trim(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_pressure pressure,
            struct drm_aigpu_trim *out);

#ifdef __cplusplus
}
#endif
#endif

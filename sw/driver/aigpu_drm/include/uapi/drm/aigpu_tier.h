/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_TIER_H
#define AIGPU_DRM_TIER_H

#include <uapi/drm/aigpu_memory.h>

/* Optional file-private compressed backing for managed software pages. */
#define DRM_AIGPU_CAP_TIER (1ULL << 10)
#define DRM_AIGPU_TIER_PAGES 64U
#define DRM_AIGPU_TRIM_PAGES 32U
#define DRM_AIGPU_PRIORITY_MAX 7U
#define DRM_AIGPU_RETAIN (1U << 0)

/* A nonzero preferred domain guides fault service. RETAIN forbids
 * eviction. Neither changes explicit prefetch or discard semantics. */
struct drm_aigpu_advice {
  __u32 flags;
  __u8 priority;
  __u8 preferred;
  __u16 reserved;
};

/* Last transfer stamp survives migration and eviction. Only resident
 * pages carry marks. An encoded zero page is saved with zero data bytes. */
struct drm_aigpu_page {
  __aligned_u64 stamp;
  struct drm_aigpu_advice advice;
  __u32 encoded;
  __u8 domain;
  __u8 marks;
  __u8 saved;
  __u8 reserved;
};

/* Context-local counters. Data volumes below exclude metadata and
 * backing allocator overhead. Cumulative counters saturate. */
struct drm_aigpu_cache {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 stamp;
  __aligned_u64 saved_bytes;
  __aligned_u64 encoded_bytes;
  __aligned_u64 saved_limit;
  __aligned_u64 encoded_limit;
  __aligned_u64 resident_system;
  __aligned_u64 resident_local;
  __aligned_u64 retained_bytes;
  __aligned_u64 evicted_bytes;
  __aligned_u64 restored_bytes;
  __aligned_u64 discarded_bytes;
  __aligned_u64 total_encoded;
  __aligned_u64 reserved;
};

#define DRM_AIGPU_TIER_GET 0U
#define DRM_AIGPU_TIER_ADVISE 1U
#define DRM_AIGPU_TIER_EVICT 2U

/* Operate on whole pages of a managed object. Range version guards
 * data as in RESIDENCY. The returned version and page array describe
 * the completed operation. No operation changes the data version. */
struct drm_aigpu_tier {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  struct drm_aigpu_range range;
  __u32 operation;
  __u32 count;
  struct drm_aigpu_advice advice;
  __aligned_u64 stamp;
  __aligned_u64 evicted_bytes;
  __aligned_u64 encoded_bytes;
  __aligned_u64 evicted; /* bit i marks a newly saved page */
  struct drm_aigpu_page pages[DRM_AIGPU_TIER_PAGES];
};

#define DRM_AIGPU_TRIM_DRY_RUN (1U << 0)
#define DRM_AIGPU_TRIM_CLEAN (1U << 1)

struct drm_aigpu_pressure {
  __aligned_u64 oldest_through; /* inclusive, zero removes the stamp filter */
  __u32 limit;
  __u32 minimum;
  __u32 flags;
  __u8 priority; /* highest priority eligible for selection */
  __u8 domain;   /* zero allows both resident domains */
  __u16 reserved;
};

/* Each record names the pre-eviction page and its backing cost. */
struct drm_aigpu_victim {
  struct drm_aigpu_range range;
  struct drm_aigpu_page before;
  __u32 encoded;
  __u32 reserved;
};

/* Select the lowest priority, then the oldest eligible pages. Require
 * at least minimum and at most limit. A dry run has no side effects and
 * does not reserve the pages for a later request. */
struct drm_aigpu_trim {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  struct drm_aigpu_pressure pressure;
  __aligned_u64 stamp;
  __aligned_u64 encoded_bytes;
  __u32 count;
  __u32 eligible;
  struct drm_aigpu_victim victims[DRM_AIGPU_TRIM_PAGES];
};

#define DRM_AIGPU_CACHE 0x16
#define DRM_AIGPU_TIER 0x17
#define DRM_AIGPU_TRIM 0x18

#define DRM_IOCTL_AIGPU_CACHE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_CACHE, struct drm_aigpu_cache)
#define DRM_IOCTL_AIGPU_TIER \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_TIER, struct drm_aigpu_tier)
#define DRM_IOCTL_AIGPU_TRIM \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_TRIM, struct drm_aigpu_trim)

#endif

/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_SERVICE_H
#define AIGPU_DRM_SERVICE_H

#include <uapi/drm/aigpu_tier.h>

/* One pending transfer, held and serviced under the device mutex. */
#define DRM_AIGPU_CAP_SERVICE (1ULL << 11)
#define DRM_AIGPU_SERVICE_PAGES 32U
#define DRM_AIGPU_SERVICE_BYTES (16ULL << 20)

#define DRM_AIGPU_SERVICE_DRY_RUN (1U << 0)
#define DRM_AIGPU_SERVICE_EVICT (1U << 1)
#define DRM_AIGPU_SERVICE_CLEAN (1U << 2)
#define DRM_AIGPU_SERVICE_FALLBACK (1U << 3)

/* A domain of zero uses each page's preferred domain or SYSTEM. If
 * FALLBACK is set, admission minimizes evictions first, then deviations
 * from that preference. Eviction filters require the EVICT flag. */
struct drm_aigpu_service_policy {
  __aligned_u64 oldest_through;
  __u32 flags;
  __u8 priority;
  __u8 domain;
  __u16 reserved;
};

/* One distinct managed page in the stalled transfer. Access combines
 * all aliases of that page. Already resident pages stay in place. */
struct drm_aigpu_demand {
  struct drm_aigpu_range range;
  struct drm_aigpu_page before;
  __u32 access;
  __u32 target;
};

/* Free space before service. The total includes device-wide pressure
 * and is capped at the largest supported working set. Candidate counts
 * exclude the full transfer working set. */
struct drm_aigpu_headroom {
  __aligned_u64 system_bytes;
  __aligned_u64 local_bytes;
  __aligned_u64 total_bytes;
  __u32 eligible_system;
  __u32 eligible_local;
};

/* Inputs are context, ticket and policy. A successful non-dry call
 * consumes the fault ticket but never retries the original transfer.
 * Restore and eviction totals count logical pages. Reclaimed and
 * encoded bytes are payloads removed from and added to saved backing. */
struct drm_aigpu_service {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 ticket;
  struct drm_aigpu_service_policy policy;
  struct drm_aigpu_headroom free;
  __aligned_u64 stamp;
  __aligned_u64 revision;
  __aligned_u64 transfer_bytes;
  __aligned_u64 evicted_bytes;
  __aligned_u64 encoded_bytes;
  __aligned_u64 restored_bytes;
  __aligned_u64 reclaimed_bytes;
  __u32 operation;
  __u32 requests;
  __u32 assigned_system;
  __u32 assigned_local;
  __u32 displaced;
  __u32 deviations;
  struct drm_aigpu_demand demand[DRM_AIGPU_SERVICE_PAGES];
  struct drm_aigpu_victim victims[DRM_AIGPU_SERVICE_PAGES];
};

#define DRM_AIGPU_SERVICE 0x19
#define DRM_IOCTL_AIGPU_SERVICE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_SERVICE, struct drm_aigpu_service)

#endif

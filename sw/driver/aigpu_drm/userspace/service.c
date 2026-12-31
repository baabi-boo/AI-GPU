// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../service/balance.h"

#include <aigpu/service.h>
#include <stdint.h>

static bool ag_valid_service_fault(const struct drm_aigpu_fault *fault) {
  if (!fault || !fault->ticket || !fault->context || !fault->object
      || fault->page_offset % DRM_AIGPU_PAGE_BYTES || fault->reserved || fault->domain
      || fault->operation != DRM_AIGPU_FAULT_GET
      || (fault->access != DRM_AIGPU_ACCESS_READ && fault->access != DRM_AIGPU_ACCESS_WRITE)) {
    return false;
  }
  return fault->address ? fault->revision && fault->address >= DRM_AIGPU_VA_BEGIN
      && fault->address < DRM_AIGPU_VA_END : !fault->revision;
}

static bool ag_compatible_ranges(const struct drm_aigpu_range *a, const struct drm_aigpu_range *b) {
  return a->object != b->object || (a->offset != b->offset && a->version == b->version);
}

static bool ag_service_range(const struct drm_aigpu_range *range) {
  return range->object && range->version && !(range->offset % DRM_AIGPU_PAGE_BYTES)
      && range->offset <= UINT64_MAX - DRM_AIGPU_PAGE_BYTES;
}

static bool ag_service_access(__u32 operation, __u32 access) {
  __u32 read = DRM_AIGPU_ACCESS_READ;
  __u32 write = DRM_AIGPU_ACCESS_WRITE;

  if (operation == DRM_AIGPU_TRANSFER_DOWNLOAD) {
    return access == read;
  }
  if (operation == DRM_AIGPU_TRANSFER_COPY) {
    return access == read || access == write || access == (read | write);
  }
  return access == write;
}

static bool ag_valid_demand(const struct drm_aigpu_fault *fault,
                            const struct drm_aigpu_service *receipt) {
  static const struct drm_aigpu_demand zero = {0};
  __u64 restored = 0, reclaimed = 0, span;
  __u32 reads = 0, writes = 0;
  bool contains = false;
  __u32 i;

  if (!receipt->requests || receipt->requests > DRM_AIGPU_SERVICE_PAGES
      || receipt->operation > DRM_AIGPU_TRANSFER_FILL || !receipt->revision
      || (fault->revision && receipt->revision != fault->revision) || !receipt->transfer_bytes
      || receipt->transfer_bytes > DRM_AIGPU_SERVICE_BYTES) {
    return false;
  }
  if ((receipt->operation == DRM_AIGPU_TRANSFER_UPLOAD
       || receipt->operation == DRM_AIGPU_TRANSFER_DOWNLOAD)
      && (receipt->transfer_bytes > DRM_AIGPU_IO_BYTES || receipt->requests > 2)) {
    return false;
  }
  span = 1 + (receipt->transfer_bytes + DRM_AIGPU_PAGE_BYTES - 2) / DRM_AIGPU_PAGE_BYTES;
  for (i = 0; i < receipt->requests; ++i) {
    const struct drm_aigpu_demand *demand = &receipt->demand[i];
    const struct drm_aigpu_range *range = &demand->range;
    __u32 j;

    if (!ag_service_range(range) || !ag_receipt_valid(&demand->before, receipt->stamp)
        || !ag_service_access(receipt->operation, demand->access)
        || ((demand->access & DRM_AIGPU_ACCESS_WRITE) && range->version == UINT64_MAX)) {
      return false;
    }
    if (demand->access & DRM_AIGPU_ACCESS_READ) {
      // All source pages appear before any destination-only pages.
      if (reads != i) {
        return false;
      }
      ++reads;
    }
    if (demand->access & DRM_AIGPU_ACCESS_WRITE) {
      ++writes;
    }
    if (range->object == fault->object && range->offset == fault->page_offset
        && (demand->access & fault->access) && !demand->before.domain) {
      contains = true;
    }
    if (demand->before.saved) {
      restored += DRM_AIGPU_PAGE_BYTES;
      reclaimed += demand->before.encoded;
    }
    for (j = 0; j < i; ++j) {
      if (!ag_compatible_ranges(range, &receipt->demand[j].range)) {
        return false;
      }
    }
  }
  for (; i < DRM_AIGPU_SERVICE_PAGES; ++i) {
    if (memcmp(&receipt->demand[i], &zero, sizeof(zero))) {
      return false;
    }
  }
  return contains && reads <= span && writes <= span && receipt->restored_bytes == restored
      && receipt->reclaimed_bytes == reclaimed;
}

/* Recompute the optimal domain counts and stable assignment from
 * the before-state. Never expose a partially validated receipt. */
static bool ag_valid_split(struct drm_aigpu_service *reply, struct ag_balance *balance) {
  const struct drm_aigpu_headroom *free = &reply->free;
  __u32 system = reply->assigned_system;
  __u32 local = reply->assigned_local;
  __u32 displaced = reply->displaced;
  __u32 deviations = reply->deviations;
  __u32 targets[DRM_AIGPU_SERVICE_PAGES];
  __u32 i;

  if (free->system_bytes % DRM_AIGPU_PAGE_BYTES || free->local_bytes % DRM_AIGPU_PAGE_BYTES
      || free->total_bytes % DRM_AIGPU_PAGE_BYTES || displaced > DRM_AIGPU_SERVICE_PAGES
      || free->total_bytes > DRM_AIGPU_SERVICE_PAGES * DRM_AIGPU_PAGE_BYTES
      || (!(reply->policy.flags & DRM_AIGPU_SERVICE_EVICT)
          && (free->eligible_local || free->eligible_system || displaced))) {
    return false;
  }
  for (i = 0; i < reply->requests; ++i) {
    targets[i] = reply->demand[i].target;
  }
  if (ag_assign_pages(reply, balance) || system != balance->system || local != balance->local
      || displaced != balance->evictions || deviations != balance->deviations) {
    return false;
  }
  for (i = 0; i < reply->requests; ++i) {
    if (targets[i] != reply->demand[i].target) {
      return false;
    }
  }
  return true;
}

static bool ag_valid_supply(const struct drm_aigpu_service *reply, const struct ag_balance *balance) {
  static const struct drm_aigpu_victim zero = {0};
  struct drm_aigpu_pressure filter = {
    .oldest_through = reply->policy.oldest_through,
    .priority = reply->policy.priority,
  };
  __u32 system = 0, local = 0, i;
  __u64 encoded = 0;

  if (reply->policy.flags & DRM_AIGPU_SERVICE_CLEAN) {
    filter.flags = DRM_AIGPU_TRIM_CLEAN;
  }
  for (i = 0; i < reply->displaced; ++i) {
    const struct drm_aigpu_victim *victim = &reply->victims[i];
    __u32 j;

    if (!ag_service_range(&victim->range) || victim->reserved || !ag_encoding_size(victim->encoded)
        || !ag_receipt_valid(&victim->before, reply->stamp)
        || !ag_victim_allowed(&filter, &victim->before)
        || (i && !ag_victim_before(victim - 1, victim))) {
      return false;
    }
    for (j = 0; j < reply->requests; ++j) {
      if (!ag_compatible_ranges(&victim->range, &reply->demand[j].range)) {
        return false;
      }
    }
    for (j = 0; j < i; ++j) {
      if (!ag_compatible_ranges(&victim->range, &reply->victims[j].range)) {
        return false;
      }
    }
    if (victim->before.domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      ++system;
    } else {
      ++local;
    }
    encoded += victim->encoded;
  }
  for (; i < DRM_AIGPU_SERVICE_PAGES; ++i) {
    if (memcmp(&reply->victims[i], &zero, sizeof(zero))) {
      return false;
    }
  }
  return system >= balance->take_system && system <= reply->free.eligible_system
      && local >= balance->take_local && local <= reply->free.eligible_local
      && reply->evicted_bytes == reply->displaced * DRM_AIGPU_PAGE_BYTES
      && reply->encoded_bytes == encoded;
}

int ag_service(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault,
               struct drm_aigpu_service_policy policy, struct drm_aigpu_service *out) {
  struct drm_aigpu_service request = { .policy = policy };
  struct ag_balance balance;
  int rc;

  if (!out || !ag_valid_service_fault(fault) || !ag_policy_valid(&policy)) {
    return -EINVAL;
  }
  request.context = fault->context;
  request.ticket = fault->ticket;
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_SERVICE, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != fault->context || request.ticket != fault->ticket
      || memcmp(&request.policy, &policy, sizeof(policy))
      || !ag_valid_demand(fault, &request) || !ag_valid_split(&request, &balance)
      || !ag_valid_supply(&request, &balance)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

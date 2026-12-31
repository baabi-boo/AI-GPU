/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_SERVICE_CLIENT_H
#define AIGPU_SERVICE_CLIENT_H

#include <aigpu/queue.h>
#include <aigpu/tier.h>
#include <uapi/drm/aigpu_service.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Number of fault transactions allowed per drive or I/O call. A
 * zero budget permits already-resident executions only. */
struct ag_pager {
  struct drm_aigpu_service_policy policy;
  __u32 budget;
};

struct ag_service_stats {
  __u64 last_ticket;
  __u64 committed_bytes;
  __u64 restored_bytes;
  __u64 evicted_bytes;
  __u64 encoded_bytes;
  __u64 reclaimed_bytes;
  __u64 deviations;
  __u32 transactions;
};

struct ag_drive_report {
  struct ag_service_stats service;
  struct drm_aigpu_step last;
  __u64 attempted;
  __u64 moved;
  __u32 sweeps;
};

struct ag_io_report {
  struct ag_service_stats service;
  struct ag_progress range;
};

/* The supplied fault must be a receipt from ag_pending_fault.
 * Dry-run receipts describe the plan without resolving the fault. */
int ag_service(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault,
               struct drm_aigpu_service_policy policy, struct drm_aigpu_service *out);

/* Progress all lanes of one context, servicing pending misses until
 * this ticket terminates, a value wait stalls or a bound is reached.
 * Use a single driver for the context. Automatic calls reject DRY_RUN. */
int ag_drive_managed(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket,
                     const struct ag_pager *pager, __u32 sweeps, struct ag_drive_report *report);

/* Split into commands whose combined source and destination span never
 * needs more than SERVICE_PAGES managed pages, even when unaligned.
 * Uses the same overlap and exclusive access rules as ag_batch_move. */
int ag_batch_managed_move(struct ag_batch *batch, __u64 destination, __u64 source, __u64 bytes);

/* Explicit host transfers with bounded fault service and checked prefix
 * progress. Requires exclusive access to the fault channel. */
int ag_managed_upload(const struct ag_endpoint *endpoint, __u64 context,
                      struct drm_aigpu_range destination, const void *data, size_t bytes,
                      const struct ag_pager *pager, struct ag_io_report *report);
int ag_managed_download(const struct ag_endpoint *endpoint, __u64 context,
                        struct drm_aigpu_range source, void *data, size_t bytes,
                        const struct ag_pager *pager, struct ag_io_report *report);

#ifdef __cplusplus
}
#endif
#endif

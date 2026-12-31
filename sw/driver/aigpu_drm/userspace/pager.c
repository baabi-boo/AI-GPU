// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../service/balance.h"

#include <aigpu/service.h>
#include <stdint.h>

static bool ag_valid_pager(const struct ag_pager *pager) {
  return pager && !(pager->policy.flags & DRM_AIGPU_SERVICE_DRY_RUN)
      && ag_policy_valid(&pager->policy);
}

/* Each service commits at most SERVICE_PAGES pages. A 32-bit budget
 * bounds all cumulative page, payload and deviation totals. */
static int ag_service_next(const struct ag_endpoint *endpoint, __u64 context,
                           const struct ag_pager *pager, struct ag_service_stats *stats) {
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service receipt;
  int rc;

  if (stats->transactions == pager->budget) {
    return -EAGAIN;
  }
  rc = ag_pending_fault(endpoint, context, &fault);
  if (rc) {
    return rc;
  }
  if (fault.ticket <= stats->last_ticket) {
    return -EPROTO;
  }
  rc = ag_service(endpoint, &fault, pager->policy, &receipt);
  if (rc) {
    return rc;
  }
  ++stats->transactions;
  stats->last_ticket = receipt.ticket;
  stats->committed_bytes += (receipt.assigned_system + receipt.assigned_local)
                          * DRM_AIGPU_PAGE_BYTES;
  stats->restored_bytes += receipt.restored_bytes;
  stats->evicted_bytes += receipt.evicted_bytes;
  stats->encoded_bytes += receipt.encoded_bytes;
  stats->reclaimed_bytes += receipt.reclaimed_bytes;
  stats->deviations += receipt.deviations;
  return 0;
}

int ag_drive_managed(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket,
                     const struct ag_pager *pager, __u32 sweeps, struct ag_drive_report *report) {
  int rc;

  if (!report) {
    return -EINVAL;
  }
  *report = (struct ag_drive_report){0};
  if (!ticket || !ag_valid_pager(pager)) {
    return -EINVAL;
  }
  rc = ag_ticket_status(endpoint, ticket);
  if (rc != -EINPROGRESS) {
    return rc;
  }
  while (report->sweeps < sweeps) {
    struct drm_aigpu_step step;

    rc = ag_step(endpoint, ticket->context, DRM_AIGPU_STEP_MAX, &step);
    if (rc) {
      return rc;
    }
    report->last = step;
    ++report->sweeps;
    report->attempted += step.attempted;
    report->moved += step.moved;
    rc = ag_ticket_status(endpoint, ticket);
    if (rc != -EINPROGRESS) {
      return rc;
    }
    if (step.faulted) {
      rc = ag_service_next(endpoint, ticket->context, pager, &report->service);
      if (rc) {
        return rc;
      }
    } else if (!step.moved) {
      return -EINPROGRESS;
    }
  }
  return -ETIMEDOUT;
}

static int ag_managed_io(const struct ag_endpoint *endpoint, __u64 context,
                         struct drm_aigpu_range range, const __u8 *source, __u8 *destination,
                         size_t bytes, const struct ag_pager *pager, struct ag_io_report *report) {
  struct drm_aigpu_fault fault;
  int rc;

  if (!report) {
    return -EINVAL;
  }
  *report = (struct ag_io_report){0};
  if (!context || !ag_valid_pager(pager) || !bytes || bytes > PTRDIFF_MAX
      || (!source && !destination)) {
    return -EINVAL;
  }
  rc = ag_pending_fault(endpoint, context, &fault);
  if (rc != -ENOENT) {
    return rc ? rc : -EBUSY;
  }
  while (report->range.completed < bytes) {
    struct ag_progress attempt;
    size_t done = report->range.completed;

    if (source) {
      rc = ag_upload(endpoint, context, range, source + done, bytes - done, &attempt);
    } else {
      rc = ag_download(endpoint, context, range, destination + done, bytes - done, &attempt);
    }
    if (attempt.version) {
      range.version = attempt.version;
      report->range.version = attempt.version;
    }
    report->range.completed += attempt.completed;
    range.offset += attempt.completed;
    if (rc != -EAGAIN || !attempt.version) {
      return rc;
    }
    rc = ag_service_next(endpoint, context, pager, &report->service);
    if (rc) {
      return rc;
    }
  }
  return 0;
}

int ag_managed_upload(const struct ag_endpoint *endpoint, __u64 context,
                      struct drm_aigpu_range destination, const void *data, size_t bytes,
                      const struct ag_pager *pager, struct ag_io_report *report) {
  return ag_managed_io(endpoint, context, destination, data, NULL, bytes, pager, report);
}

int ag_managed_download(const struct ag_endpoint *endpoint, __u64 context,
                        struct drm_aigpu_range source, void *data, size_t bytes,
                        const struct ag_pager *pager, struct ag_io_report *report) {
  return ag_managed_io(endpoint, context, source, NULL, data, bytes, pager, report);
}

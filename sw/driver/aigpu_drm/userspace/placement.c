// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

struct ag_candidate {
  __u64 queues;
  __u64 local_left;
  __u64 system_left;
  __u32 queue_slack;
  __u32 index;
};

static __u32 ag_bits(__u64 value) {
  __u32 bits = 0;

  while (value) {
    ++bits;
    value &= value - 1;
  }
  return bits;
}

static int ag_validate_request(const struct ag_placement *request) {
  if (!request || !request->queue_count || request->queue_count > 64
      || ag_bits(request->minimum_queues) > request->queue_count
      || (!request->local_bytes && !request->system_bytes)
      || request->local_bytes % DRM_AIGPU_PAGE_BYTES || request->system_bytes % DRM_AIGPU_PAGE_BYTES
      || (request->slice != AG_ANY_SLICE && (!request->revision || request->slice >= DRM_AIGPU_MAX_SLICES))) {
    return -EINVAL;
  }
  return 0;
}

static struct ag_candidate ag_consider(const struct drm_aigpu_slice *slice,
                                        const struct ag_placement *request) {
  const struct drm_aigpu_resources *limit = &slice->spec.resources;
  __u64 available = limit->queues & ~slice->used.queues;
  struct ag_candidate candidate = {0};

  if (slice->state != DRM_AIGPU_SLICE_ACTIVE || (request->minimum_queues & ~available)
      || ag_bits(available) < request->queue_count || slice->used.local_bytes > limit->local_bytes
      || slice->used.system_bytes > limit->system_bytes
      || request->local_bytes > limit->local_bytes - slice->used.local_bytes
      || request->system_bytes > limit->system_bytes - slice->used.system_bytes) {
    return candidate;
  }
  candidate.queue_slack = ag_bits(available) - request->queue_count;
  candidate.local_left = limit->local_bytes - slice->used.local_bytes - request->local_bytes;
  candidate.system_left = limit->system_bytes - slice->used.system_bytes - request->system_bytes;
  candidate.queues = request->minimum_queues;
  available &= ~request->minimum_queues;
  while (ag_bits(candidate.queues) < request->queue_count) {
    candidate.queues |= available & (0ULL - available);
    available &= available - 1;
  }
  return candidate;
}

static int ag_better(const struct ag_candidate *candidate, const struct ag_candidate *best) {
  if (!candidate->queues) {
    return 0;
  }
  if (!best->queues || candidate->queue_slack != best->queue_slack) {
    return !best->queues || candidate->queue_slack < best->queue_slack;
  }
  if (candidate->local_left != best->local_left) {
    return candidate->local_left < best->local_left;
  }
  return candidate->system_left < best->system_left;
}

int ag_place(const struct ag_snapshot *snapshot, const struct ag_placement *request,
             struct drm_aigpu_context *out) {
  struct ag_candidate best = {0};
  __u32 i;

  if (!snapshot || !out || ag_validate_request(request) || !snapshot->device.layout_revision
      || !snapshot->device.slices || snapshot->device.slices > DRM_AIGPU_MAX_SLICES) {
    return -EINVAL;
  }
  if (request->revision && request->revision != snapshot->device.layout_revision) {
    return -ESTALE;
  }
  if (request->slice != AG_ANY_SLICE) {
    if (request->slice >= snapshot->device.slices) {
      return -ENOENT;
    }
    if (!(snapshot->visible & (1U << request->slice))) {
      return -EACCES;
    }
  }
  for (i = 0; i < snapshot->device.slices; ++i) {
    const struct drm_aigpu_slice *slice = &snapshot->slices[i];
    struct ag_candidate candidate;

    if (!(snapshot->visible & (1U << i)) || (request->slice != AG_ANY_SLICE && request->slice != i)) {
      continue;
    }
    if (slice->index != i || slice->revision != snapshot->device.layout_revision) {
      return -EINVAL;
    }
    candidate = ag_consider(slice, request);
    if (ag_better(&candidate, &best)) {
      best = candidate;
      best.index = i;
    }
  }
  if (!best.queues) {
    return -ENOSPC;
  }

  memset(out, 0, sizeof(*out));
  out->header.version = DRM_AIGPU_VERSION;
  out->header.size = sizeof(*out);
  out->operation = DRM_AIGPU_CONTEXT_CREATE;
  out->revision = snapshot->device.layout_revision;
  out->slice = best.index;
  out->reservation.queues = best.queues;
  out->reservation.local_bytes = request->local_bytes;
  out->reservation.system_bytes = request->system_bytes;
  return 0;
}

int ag_acquire(const struct ag_endpoint *endpoint, const struct ag_placement *request,
               struct drm_aigpu_context *out) {
  __u32 attempt;

  if (!out || ag_validate_request(request)) {
    return -EINVAL;
  }
  for (attempt = 0; attempt < AG_ATTEMPTS; ++attempt) {
    struct ag_snapshot snapshot;
    struct drm_aigpu_context context;
    int rc = ag_snapshot_read(endpoint, &snapshot);

    if (!rc) {
      rc = ag_place(&snapshot, request, &context);
    }
    if (rc) {
      return rc;
    }
    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_CONTEXT, &context, sizeof(context));
    if (rc == -EBUSY || rc == -ENOSPC || (rc == -ESTALE && !request->revision)) {
      continue;
    }
    if (rc) {
      return rc;
    }
    if (!context.handle || context.state != DRM_AIGPU_CONTEXT_READY) {
      return -EPROTO;
    }
    *out = context;
    return 0;
  }
  return -EAGAIN;
}

int ag_release(const struct ag_endpoint *endpoint, __u64 handle) {
  struct drm_aigpu_context context = {0};

  if (!handle) {
    return -EINVAL;
  }
  context.operation = DRM_AIGPU_CONTEXT_DESTROY;
  context.handle = handle;
  return ag_submit(endpoint, DRM_IOCTL_AIGPU_CONTEXT, &context, sizeof(context));
}

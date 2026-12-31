// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

static int ag_read_inventory(const struct ag_endpoint *endpoint, struct drm_aigpu_query *query) {
  int rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_QUERY, query, sizeof(*query));

  if (rc) {
    return rc;
  }
  if (!(query->capabilities & DRM_AIGPU_CAP_SLICES) || !query->layout_revision
      || query->page_bytes != DRM_AIGPU_PAGE_BYTES || !query->slices
      || query->slices > DRM_AIGPU_MAX_SLICES || !query->available.queues) {
    return -EPROTO;
  }
  return 0;
}

static int ag_snapshot_try(const struct ag_endpoint *endpoint, struct ag_snapshot *snapshot) {
  struct drm_aigpu_query final = {0};
  __u32 i;
  int rc;

  rc = ag_read_inventory(endpoint, &snapshot->device);
  if (rc) {
    return rc;
  }
  for (i = 0; i < snapshot->device.slices; ++i) {
    struct drm_aigpu_slice slice = {0};

    slice.revision = snapshot->device.layout_revision;
    slice.index = i;
    slice.operation = DRM_AIGPU_SLICE_GET;
    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_SLICE, &slice, sizeof(slice));
    if (rc == -EACCES) {
      continue;
    }
    if (rc) {
      return rc;
    }
    if (slice.index != i || slice.revision != snapshot->device.layout_revision
        || slice.state < DRM_AIGPU_SLICE_ACTIVE || slice.state > DRM_AIGPU_SLICE_FAULTED
        || !slice.spec.resources.queues || (slice.spec.resources.queues & ~snapshot->device.available.queues)
        || (slice.used.queues & ~slice.spec.resources.queues)
        || slice.used.local_bytes > slice.spec.resources.local_bytes
        || slice.used.system_bytes > slice.spec.resources.system_bytes) {
      return -EPROTO;
    }
    snapshot->visible |= 1U << i;
    snapshot->slices[i] = slice;
  }
  rc = ag_read_inventory(endpoint, &final);
  if (rc) {
    return rc;
  }
  if (final.layout_revision != snapshot->device.layout_revision) {
    return -ESTALE;
  }
  return final.slices == snapshot->device.slices ? 0 : -EPROTO;
}

int ag_snapshot_read(const struct ag_endpoint *endpoint, struct ag_snapshot *out) {
  __u32 attempt;

  if (!out) {
    return -EINVAL;
  }
  for (attempt = 0; attempt < AG_ATTEMPTS; ++attempt) {
    struct ag_snapshot snapshot = {0};
    int rc = ag_snapshot_try(endpoint, &snapshot);

    if (rc == -ESTALE) {
      continue;
    }
    if (!rc) {
      *out = snapshot;
    }
    return rc;
  }
  return -EAGAIN;
}

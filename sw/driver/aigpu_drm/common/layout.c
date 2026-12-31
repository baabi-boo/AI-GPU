// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../health/internal.h"

void ag_default_layout(struct ag_device *device) {
  struct ag_slice *slice = &device->slices[0];

  device->slice_count = 1;
  slice->spec.owner_uid = DRM_AIGPU_PUBLIC;
  slice->spec.resources = device->inventory.available;
  slice->state = DRM_AIGPU_SLICE_ACTIVE;
}

/* Reserve physical units once per layout. A slice's local budget cannot
 * borrow capacity from channels that it does not own. */
static int ag_charge_units(const struct drm_aigpu_resources *request,
                           struct drm_aigpu_resources *remaining, __u64 bytes_per_channel) {
  if (!request->clusters || !request->cache_banks || !request->channels || !request->queues
      || !request->local_bytes || !request->system_bytes
      || !ag_page_aligned(request->local_bytes) || !ag_page_aligned(request->system_bytes)) {
    return -EINVAL;
  }
  if ((request->clusters & ~remaining->clusters)
      || (request->cache_banks & ~remaining->cache_banks)
      || (request->channels & ~remaining->channels)
      || (request->queues & ~remaining->queues)
      || request->system_bytes > remaining->system_bytes
      || request->local_bytes > remaining->local_bytes
      || request->local_bytes > bytes_per_channel * ag_count_bits(request->channels)) {
    return -ENOSPC;
  }
  remaining->clusters &= ~request->clusters;
  remaining->cache_banks &= ~request->cache_banks;
  remaining->channels &= ~request->channels;
  remaining->queues &= ~request->queues;
  remaining->system_bytes -= request->system_bytes;
  remaining->local_bytes -= request->local_bytes;
  return 0;
}

static int ag_validate_layout(const struct ag_device *device, const struct drm_aigpu_layout *layout) {
  const struct drm_aigpu_slice_spec empty = {0};
  struct drm_aigpu_resources remaining = device->inventory.available;
  __u64 per_channel = ag_channel_bytes(&remaining);
  __u32 i;

  if (layout->reserved || layout->count > DRM_AIGPU_MAX_SLICES) {
    return -EINVAL;
  }
  if (!layout->count && ag_restricted(device, &remaining)) {
    return -EIO;
  }
  for (i = 0; i < layout->count; ++i) {
    int rc;

    if (layout->slices[i].reserved) {
      return -EINVAL;
    }
    if (ag_restricted(device, &layout->slices[i].resources)) {
      return -EIO;
    }
    rc = ag_charge_units(&layout->slices[i].resources, &remaining, per_channel);
    if (rc) {
      return rc;
    }
  }
  for (; i < DRM_AIGPU_MAX_SLICES; ++i) {
    if (memcmp(&layout->slices[i], &empty, sizeof(empty))) {
      return -EINVAL;
    }
  }
  return 0;
}

int ag_apply_layout(struct ag_file *file, struct drm_aigpu_layout *layout) {
  struct ag_device *device = file->device;
  struct ag_file *recipient;
  __u32 i;
  int rc;

  if (!file->admin) {
    return -EPERM;
  }
  if (layout->revision != device->revision) {
    return -ESTALE;
  }
  if (device->revision == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  rc = ag_validate_layout(device, layout);
  if (rc) {
    return rc;
  }
  for (i = 0; i < device->slice_count; ++i) {
    if (device->slices[i].contexts) {
      return -EBUSY;
    }
  }

  ++device->revision;
  memset(device->slices, 0, sizeof(device->slices));
  if (layout->count) {
    device->slice_count = layout->count;
    for (i = 0; i < layout->count; ++i) {
      device->slices[i].spec = layout->slices[i];
      device->slices[i].state = DRM_AIGPU_SLICE_ACTIVE;
    }
  } else {
    ag_default_layout(device);
  }
  layout->revision = device->revision;
  for (recipient = device->files; recipient; recipient = recipient->next) {
    ag_post(recipient, DRM_AIGPU_EVENT_LAYOUT, 0, 0, device->slice_count);
  }
  return 0;
}

static int ag_control_slice(struct ag_device *device, __u32 index, __u32 operation) {
  struct ag_slice *slice = &device->slices[index];
  __u32 event;

  switch (operation) {
  case DRM_AIGPU_SLICE_DRAIN:
    if (slice->state != DRM_AIGPU_SLICE_ACTIVE) {
      return -EALREADY;
    }
    if (slice->contexts) {
      slice->state = DRM_AIGPU_SLICE_DRAINING;
      event = DRM_AIGPU_EVENT_DRAINING;
    } else {
      slice->state = DRM_AIGPU_SLICE_STOPPED;
      event = DRM_AIGPU_EVENT_STOPPED;
    }
    break;
  case DRM_AIGPU_SLICE_RESET:
    if (slice->resets == AG_MAX_U64) {
      return -EOVERFLOW;
    }
    ++slice->resets;
    slice->state = DRM_AIGPU_SLICE_FAULTED;
    ag_invalidate_contexts(device, index);
    event = DRM_AIGPU_EVENT_RESET;
    break;
  case DRM_AIGPU_SLICE_RESUME:
    if (slice->state == DRM_AIGPU_SLICE_ACTIVE) {
      return -EALREADY;
    }
    if (slice->contexts) {
      return -EBUSY;
    }
    if (ag_restricted(device, &slice->spec.resources)) {
      return -EIO;
    }
    slice->state = DRM_AIGPU_SLICE_ACTIVE;
    event = DRM_AIGPU_EVENT_RESUMED;
    break;
  default:
    return -EINVAL;
  }
  ag_slice_event(device, event, index, slice->resets);
  return 0;
}

int ag_slice_command(struct ag_file *file, struct drm_aigpu_slice *request) {
  struct ag_device *device = file->device;
  struct ag_slice *slice;

  if (request->revision != device->revision) {
    return -ESTALE;
  }
  if (request->index >= device->slice_count) {
    return -ENOENT;
  }
  slice = &device->slices[request->index];
  if (!ag_can_use(file, slice)) {
    return -EACCES;
  }
  if (request->operation != DRM_AIGPU_SLICE_GET) {
    int rc;

    if (!file->admin) {
      return -EPERM;
    }
    rc = ag_control_slice(device, request->index, request->operation);
    if (rc) {
      return rc;
    }
  }
  request->spec = slice->spec;
  request->used = slice->used;
  request->resets = slice->resets;
  request->state = slice->state;
  request->contexts = slice->contexts;
  return 0;
}

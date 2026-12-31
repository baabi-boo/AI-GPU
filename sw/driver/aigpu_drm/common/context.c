// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../memory/memory.h"

struct ag_context *ag_find_context(struct ag_file *file, __u64 handle) {
  __u32 i;

  for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
    if (file->contexts[i].handle == handle) {
      return &file->contexts[i];
    }
  }
  return NULL;
}

static int ag_reserve(struct ag_slice *slice, const struct drm_aigpu_reservation *request) {
  const struct drm_aigpu_resources *limit = &slice->spec.resources;
  struct drm_aigpu_reservation *used = &slice->used;

  if (slice->state != DRM_AIGPU_SLICE_ACTIVE) {
    return -EBUSY;
  }
  if (!request->queues || (!request->local_bytes && !request->system_bytes)
      || (request->queues & ~limit->queues) || !ag_page_aligned(request->local_bytes)
      || !ag_page_aligned(request->system_bytes)) {
    return -EINVAL;
  }
  if ((request->queues & used->queues) || request->local_bytes > limit->local_bytes - used->local_bytes
      || request->system_bytes > limit->system_bytes - used->system_bytes) {
    return -ENOSPC;
  }
  used->queues |= request->queues;
  used->local_bytes += request->local_bytes;
  used->system_bytes += request->system_bytes;
  ++slice->contexts;
  return 0;
}

static int ag_create_context(struct ag_file *file, struct drm_aigpu_context *request) {
  struct ag_device *device = file->device;
  struct ag_context *context;
  struct ag_slice *slice;
  int rc;

  if (request->handle) {
    return -EINVAL;
  }
  if (request->revision != device->revision) {
    return -ESTALE;
  }
  if (request->slice >= device->slice_count) {
    return -ENOENT;
  }
  slice = &device->slices[request->slice];
  if (!ag_can_use(file, slice)) {
    return -EACCES;
  }
  if (!device->next_context) {
    return -EOVERFLOW;
  }
  context = ag_find_context(file, 0);
  if (!context) {
    return -EMFILE;
  }
  rc = ag_reserve(slice, &request->reservation);
  if (rc) {
    return rc;
  }

  context->handle = device->next_context++;
  context->slice = request->slice;
  context->reservation = request->reservation;
  context->state = DRM_AIGPU_CONTEXT_READY;
  request->handle = context->handle;
  request->state = context->state;
  ag_post(file, DRM_AIGPU_EVENT_CREATED, context->slice, context->handle, context->reservation.queues);
  return 0;
}

void ag_drop_context(struct ag_file *file, struct ag_context *context) {
  struct ag_device *device = file->device;
  struct ag_slice *slice = &device->slices[context->slice];

  ag_clear_space(context);
  slice->used.queues &= ~context->reservation.queues;
  slice->used.local_bytes -= context->reservation.local_bytes;
  slice->used.system_bytes -= context->reservation.system_bytes;
  --slice->contexts;
  ag_post(file, DRM_AIGPU_EVENT_DESTROYED, context->slice, context->handle, context->state);
  if (!slice->contexts && slice->state == DRM_AIGPU_SLICE_DRAINING) {
    slice->state = DRM_AIGPU_SLICE_STOPPED;
    ag_slice_event(device, DRM_AIGPU_EVENT_STOPPED, context->slice, slice->resets);
  }
  memset(context, 0, sizeof(*context));
}

void ag_invalidate_contexts(struct ag_device *device, __u32 index) {
  struct ag_file *file;

  for (file = device->files; file; file = file->next) {
    __u32 i;

    for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
      struct ag_context *context = &file->contexts[i];

      if (context->handle && context->slice == index && context->state == DRM_AIGPU_CONTEXT_READY) {
        context->state = DRM_AIGPU_CONTEXT_LOST;
        ag_post(file, DRM_AIGPU_EVENT_LOST, index, context->handle, device->slices[index].resets);
      }
    }
  }
}

int ag_context_command(struct ag_file *file, struct drm_aigpu_context *request) {
  struct ag_context *context;

  if (request->reserved) {
    return -EINVAL;
  }
  if (request->operation == DRM_AIGPU_CONTEXT_CREATE) {
    return ag_create_context(file, request);
  }
  if ((request->operation != DRM_AIGPU_CONTEXT_GET
       && request->operation != DRM_AIGPU_CONTEXT_DESTROY) || !request->handle) {
    return -EINVAL;
  }
  context = ag_find_context(file, request->handle);
  if (!context) {
    return -ENOENT;
  }
  request->revision = file->device->revision;
  request->slice = context->slice;
  request->reservation = context->reservation;
  request->state = context->state;
  if (request->operation == DRM_AIGPU_CONTEXT_DESTROY) {
    ag_drop_context(file, context);
  }
  return 0;
}

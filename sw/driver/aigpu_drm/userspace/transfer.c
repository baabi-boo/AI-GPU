// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/memory.h>
#include <stdint.h>

static int ag_io_guard(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                       size_t bytes, __u32 access, __u64 *version) {
  if (range.object) {
    struct drm_aigpu_bo object;
    int rc = ag_buffer_info(endpoint, context, range.object, &object);

    if (rc) {
      return rc;
    }
    if (range.version && range.version != object.version) {
      return -ESTALE;
    }
    if (range.offset >= object.bytes || bytes > object.bytes - range.offset) {
      return -ERANGE;
    }
    if (access & ~object.access) {
      return -EACCES;
    }
    *version = object.version;
    return 0;
  } else {
    struct ag_vm_snapshot snapshot;
    int rc = ag_vm_read(endpoint, context, &snapshot);

    if (rc) {
      return rc;
    }
    if (range.version && range.version != snapshot.memory.revision) {
      return -ESTALE;
    }
    rc = ag_vm_check(&snapshot, range.offset, bytes, access);
    if (!rc) {
      *version = snapshot.memory.revision;
    }
    return rc;
  }
}

static int ag_io(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                 const __u8 *source, __u8 *destination, size_t bytes, struct ag_progress *progress) {
  __u32 access = source ? DRM_AIGPU_ACCESS_WRITE : DRM_AIGPU_ACCESS_READ;
  size_t completed = 0;
  int rc;

  if (!progress) {
    return -EINVAL;
  }
  progress->completed = 0;
  progress->version = 0;
  if ((!source && !destination) || !bytes || bytes > PTRDIFF_MAX) {
    return -EINVAL;
  }
  rc = ag_io_guard(endpoint, context, range, bytes, access, &range.version);
  if (rc) {
    return rc;
  }
  progress->version = range.version;
  while (completed < bytes) {
    struct drm_aigpu_transfer request = { .context = context };
    size_t available = bytes - completed;
    size_t count = available < sizeof(request.data) ? available : sizeof(request.data);
    const struct drm_aigpu_range *response;
    const struct drm_aigpu_range *unused;
    __u32 operation = source ? DRM_AIGPU_TRANSFER_UPLOAD : DRM_AIGPU_TRANSFER_DOWNLOAD;
    __u64 expected = range.version;

    request.bytes = count;
    request.operation = operation;
    if (source) {
      unused = &request.source;
      request.destination = range;
      memcpy(request.data, source + completed, count);
      response = &request.destination;
      if (range.object) {
        ++expected;
      }
    } else {
      unused = &request.destination;
      request.source = range;
      response = &request.source;
    }
    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_TRANSFER, &request, sizeof(request));
    if (rc) {
      return rc;
    }
    if (request.context != context || request.bytes != count || request.operation != operation
        || request.width || !response->version || response->version != expected
        || response->object != range.object || response->offset != range.offset
        || unused->object || unused->offset || unused->version) {
      return -EPROTO;
    }
    if (destination) {
      memcpy(destination + completed, request.data, count);
    }
    completed += count;
    range.offset += count;
    range.version = response->version;
    progress->completed = completed;
    progress->version = range.version;
  }
  return 0;
}

int ag_upload(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range destination,
              const void *data, size_t bytes, struct ag_progress *progress) {
  return ag_io(endpoint, context, destination, data, NULL, bytes, progress);
}

int ag_download(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range source,
                void *data, size_t bytes, struct ag_progress *progress) {
  return ag_io(endpoint, context, source, NULL, data, bytes, progress);
}

static int ag_push(const struct ag_endpoint *endpoint, struct drm_aigpu_transfer *request,
                   __u64 *version) {
  const struct drm_aigpu_range destination = request->destination;
  const struct drm_aigpu_range source = request->source;
  __u32 width = request->width;
  __u64 bytes = request->bytes;
  __u64 context = request->context;
  __u32 operation = request->operation;
  int rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_TRANSFER, request, sizeof(*request));

  if (rc) {
    return rc;
  }
  if (request->bytes != bytes || request->context != context || request->operation != operation
      || request->width != width || request->source.object != source.object
      || request->source.offset != source.offset
      || (operation == DRM_AIGPU_TRANSFER_COPY) != (request->source.version != 0)
      || (source.version && request->source.version != source.version)
      || request->destination.object != destination.object
      || request->destination.offset != destination.offset || !request->destination.version
      || (destination.version
          && request->destination.version != destination.version + (destination.object != 0))) {
    return -EPROTO;
  }
  if (version) {
    *version = request->destination.version;
  }
  return 0;
}

int ag_copy(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range source,
            struct drm_aigpu_range destination, __u64 bytes, __u64 *version) {
  struct drm_aigpu_transfer request = {
    .context = context,
    .operation = DRM_AIGPU_TRANSFER_COPY,
    .source = source,
    .destination = destination,
    .bytes = bytes,
  };

  return ag_push(endpoint, &request, version);
}

int ag_fill(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range destination,
            const void *pattern, size_t width, __u64 bytes, __u64 *version) {
  struct drm_aigpu_transfer request = {
    .context = context,
    .operation = DRM_AIGPU_TRANSFER_FILL,
    .destination = destination,
    .bytes = bytes,
  };

  if (!pattern || !width || width > 16 || (width & (width - 1))) {
    return -EINVAL;
  }
  request.width = width;
  memcpy(request.data, pattern, width);
  return ag_push(endpoint, &request, version);
}

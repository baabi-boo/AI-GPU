// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/memory.h>
#include <stdint.h>

static int ag_unpack_pages(const struct drm_aigpu_residency *request,
                           struct ag_page_status *pages, size_t count) {
  size_t i;

  for (i = 0; i < 4; ++i) {
    if ((request->system[i] & request->local[i])
        || (request->accessed[i] & ~(request->system[i] | request->local[i]))
        || (request->dirty[i] & ~request->accessed[i])) {
      return -EPROTO;
    }
  }
  for (i = 0; i < count; ++i) {
    __u64 bit = 1ULL << (i % 64);

    pages[i].domain = 0;
    pages[i].marks = 0;
    if (request->system[i / 64] & bit) {
      pages[i].domain = DRM_AIGPU_DOMAIN_SYSTEM;
    } else if (request->local[i / 64] & bit) {
      pages[i].domain = DRM_AIGPU_DOMAIN_LOCAL;
    }
    if (request->accessed[i / 64] & bit) {
      pages[i].marks |= DRM_AIGPU_MARK_ACCESSED;
    }
    if (request->dirty[i / 64] & bit) {
      pages[i].marks |= DRM_AIGPU_MARK_DIRTY;
    }
  }
  return 0;
}

static int ag_page_batches(const struct ag_endpoint *endpoint, __u64 context,
                           struct drm_aigpu_range range, __u64 bytes, __u32 action,
                           __u32 domain, struct ag_page_status *pages, struct ag_progress *progress) {
  const __u64 limit = DRM_AIGPU_RESIDENCY_PAGES * DRM_AIGPU_PAGE_BYTES;
  struct drm_aigpu_bo object;
  int rc;

  if (!progress) {
    return -EINVAL;
  }
  progress->completed = 0;
  progress->version = 0;
  if (!range.object || !bytes || bytes % DRM_AIGPU_PAGE_BYTES || range.offset % DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  rc = ag_buffer_info(endpoint, context, range.object, &object);
  if (rc) {
    return rc;
  }
  if (object.domain != DRM_AIGPU_DOMAIN_MANAGED) {
    return -EINVAL;
  }
  if (range.offset >= object.bytes || bytes > object.bytes - range.offset) {
    return -ERANGE;
  }
  if (range.version && range.version != object.version) {
    return -ESTALE;
  }
  progress->version = object.version;
  while (progress->completed < bytes) {
    __u64 remaining = bytes - progress->completed;
    __u64 chunk = remaining < limit ? remaining : limit;
    struct drm_aigpu_residency request = {
      .context = context,
      .object = range.object,
      .offset = range.offset + progress->completed,
      .bytes = chunk,
      .operation = action,
      .domain = domain,
      .version = progress->version,
    };

    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_RESIDENCY, &request, sizeof(request));
    if (rc) {
      return rc;
    }
    if (request.context != context || request.object != range.object || request.bytes != chunk
        || request.offset != range.offset + progress->completed || request.operation != action
        || request.domain != domain || request.version < progress->version) {
      return -EPROTO;
    }
    if (request.version != progress->version
        && (action != DRM_AIGPU_RESIDENCY_DISCARD || request.version != progress->version + 1)) {
      return -EPROTO;
    }
    if (pages) {
      rc = ag_unpack_pages(&request, pages, chunk / DRM_AIGPU_PAGE_BYTES);
      if (rc) {
        return rc;
      }
      pages += chunk / DRM_AIGPU_PAGE_BYTES;
    }
    progress->completed += chunk;
    progress->version = request.version;
  }
  return 0;
}

int ag_pages(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
             size_t count, int clear_marks, struct ag_page_status *pages, struct ag_progress *progress) {
  __u32 action = clear_marks ? DRM_AIGPU_RESIDENCY_CLEAR_MARKS : DRM_AIGPU_RESIDENCY_GET;

  if (progress) {
    *progress = (struct ag_progress){0};
  }
  if (!pages || count > PTRDIFF_MAX / sizeof(*pages) || (clear_marks != 0 && clear_marks != 1)) {
    return -EINVAL;
  }
#if SIZE_MAX > UINT64_MAX / DRM_AIGPU_PAGE_BYTES
  if (count > UINT64_MAX / DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
#endif
  return ag_page_batches(endpoint, context, object, (__u64)count * DRM_AIGPU_PAGE_BYTES,
                         action, 0, pages, progress);
}

int ag_prefetch(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
                __u64 bytes, __u32 domain, struct ag_progress *progress) {
  return ag_page_batches(endpoint, context, object, bytes, DRM_AIGPU_RESIDENCY_PREFETCH,
                         domain, NULL, progress);
}

int ag_discard(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
               __u64 bytes, struct ag_progress *progress) {
  return ag_page_batches(endpoint, context, object, bytes, DRM_AIGPU_RESIDENCY_DISCARD,
                         0, NULL, progress);
}

int ag_pending_fault(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_fault *out) {
  struct drm_aigpu_fault fault = { .context = context, .operation = DRM_AIGPU_FAULT_GET };
  int rc;

  if (!out) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_FAULT, &fault, sizeof(fault));
  if (rc) {
    return rc;
  }
  if (fault.context != context || !fault.ticket || !fault.object
      || fault.page_offset % DRM_AIGPU_PAGE_BYTES || fault.reserved) {
    return -EPROTO;
  }
  *out = fault;
  return 0;
}

static int ag_reply_fault(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault,
                          __u32 operation, __u32 domain) {
  struct drm_aigpu_fault reply = {0};

  if (!fault || !fault->ticket || !fault->context) {
    return -EINVAL;
  }
  reply.context = fault->context;
  reply.ticket = fault->ticket;
  reply.operation = operation;
  reply.domain = domain;
  return ag_submit(endpoint, DRM_IOCTL_AIGPU_FAULT, &reply, sizeof(reply));
}

int ag_resolve(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault, __u32 domain) {
  return ag_reply_fault(endpoint, fault, DRM_AIGPU_FAULT_RESOLVE, domain);
}

int ag_cancel_fault(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault) {
  return ag_reply_fault(endpoint, fault, DRM_AIGPU_FAULT_CANCEL, 0);
}

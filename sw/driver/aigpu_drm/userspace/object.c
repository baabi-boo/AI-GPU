// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/memory.h>

int ag_memory_info(const struct ag_endpoint *endpoint, __u64 context,
                   struct drm_aigpu_memory *out) {
  struct drm_aigpu_memory query = { .context = context };
  int rc;

  if (!out || !context) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_MEMORY, &query, sizeof(query));
  if (rc) {
    return rc;
  }
  if (query.context != context || !query.revision || query.reserved
      || query.mappings > DRM_AIGPU_MAX_MAPPINGS || query.objects > DRM_AIGPU_MAX_OBJECTS
      || query.virtual_bytes > query.max_virtual_bytes
      || query.managed_bytes > query.max_managed_bytes
      || query.local_bytes > query.max_resident_bytes
      || query.system_bytes > query.max_resident_bytes - query.local_bytes) {
    return -EPROTO;
  }
  *out = query;
  return 0;
}

static int ag_buffer_command(const struct ag_endpoint *endpoint, __u64 context, __u64 handle,
                             __u32 operation, __u32 domain, __u64 bytes, struct drm_aigpu_bo *out) {
  struct drm_aigpu_bo record = {
    .context = context,
    .handle = handle,
    .operation = operation,
    .domain = domain,
    .bytes = bytes,
  };
  int rc;

  if (!context || (!handle && operation != DRM_AIGPU_BO_CREATE)) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_BO, &record, sizeof(record));
  if (rc) {
    return rc;
  }
  if (record.context != context || record.operation != operation || !record.handle
      || (handle && record.handle != handle) || !record.version || !record.bytes
      || (record.bytes % DRM_AIGPU_PAGE_BYTES) || record.reserved
      || (record.access != DRM_AIGPU_ACCESS_READ
          && record.access != (DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE))
      || record.mapped_bytes % DRM_AIGPU_PAGE_BYTES
      || (record.domain != DRM_AIGPU_DOMAIN_LOCAL && record.domain != DRM_AIGPU_DOMAIN_SYSTEM
          && record.domain != DRM_AIGPU_DOMAIN_MANAGED)
      || (operation == DRM_AIGPU_BO_CREATE && (record.domain != domain || record.bytes != bytes))) {
    return -EPROTO;
  }
  if (out) {
    *out = record;
  }
  return 0;
}

int ag_buffer_new(const struct ag_endpoint *endpoint, __u64 context, __u32 domain, __u64 bytes,
                  struct drm_aigpu_bo *out) {
  if (!out) {
    return -EINVAL;
  }
  return ag_buffer_command(endpoint, context, 0, DRM_AIGPU_BO_CREATE, domain, bytes, out);
}

int ag_buffer_info(const struct ag_endpoint *endpoint, __u64 context, __u64 handle,
                   struct drm_aigpu_bo *out) {
  if (!out) {
    return -EINVAL;
  }
  return ag_buffer_command(endpoint, context, handle, DRM_AIGPU_BO_GET, 0, 0, out);
}

int ag_buffer_seal(const struct ag_endpoint *endpoint, __u64 context, __u64 handle) {
  return ag_buffer_command(endpoint, context, handle, DRM_AIGPU_BO_SEAL, 0, 0, NULL);
}

int ag_buffer_delete(const struct ag_endpoint *endpoint, __u64 context, __u64 handle) {
  return ag_buffer_command(endpoint, context, handle, DRM_AIGPU_BO_DESTROY, 0, 0, NULL);
}

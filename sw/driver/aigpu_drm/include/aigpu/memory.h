/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_MEMORY_CLIENT_H
#define AIGPU_DRM_MEMORY_CLIENT_H

#include <aigpu/control.h>
#include <uapi/drm/aigpu_memory.h>

#ifdef __cplusplus
extern "C" {
#endif

struct ag_vm_snapshot {
  struct drm_aigpu_memory memory;
  struct drm_aigpu_binding mappings[DRM_AIGPU_MAX_MAPPINGS];
};

/* Inclusive lower limit, exclusive upper limit. Both guards and the
 * payload must fit between them. Guards are placement preferences only. */
struct ag_gap {
  __u64 begin;
  __u64 end;
  __u64 bytes;
  __u64 alignment;
  __u64 before;
  __u64 after;
  int high;
};

/* Multi-command I/O reports the exact completed prefix, including when
 * another user changed the version in the middle of a transfer. */
struct ag_progress {
  __u64 completed;
  __u64 version;
};

int ag_memory_info(const struct ag_endpoint *endpoint, __u64 context,
                   struct drm_aigpu_memory *out);
int ag_buffer_new(const struct ag_endpoint *endpoint, __u64 context, __u32 domain, __u64 bytes,
                  struct drm_aigpu_bo *out);
int ag_buffer_info(const struct ag_endpoint *endpoint, __u64 context, __u64 handle,
                   struct drm_aigpu_bo *out);
int ag_buffer_seal(const struct ag_endpoint *endpoint, __u64 context, __u64 handle);
int ag_buffer_delete(const struct ag_endpoint *endpoint, __u64 context, __u64 handle);

int ag_vm_read(const struct ag_endpoint *endpoint, __u64 context, struct ag_vm_snapshot *out);
int ag_vm_gap(const struct ag_vm_snapshot *snapshot, const struct ag_gap *gap, __u64 *address);
int ag_vm_check(const struct ag_vm_snapshot *snapshot, __u64 address, __u64 bytes, __u32 access);
int ag_vm_apply(const struct ag_endpoint *endpoint, __u64 context, __u64 *revision,
                const struct drm_aigpu_binding *bindings, size_t count);
int ag_vm_insert(const struct ag_endpoint *endpoint, __u64 context, __u64 object, __u64 offset,
                 __u32 access, const struct ag_gap *gap, __u64 *address, __u64 *revision);

struct ag_page_status {
  __u32 domain; /* zero if not resident */
  __u32 marks;
};

int ag_pages(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
             size_t count, int clear_marks, struct ag_page_status *pages, struct ag_progress *progress);
int ag_prefetch(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
                __u64 bytes, __u32 domain, struct ag_progress *progress);
int ag_discard(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range object,
               __u64 bytes, struct ag_progress *progress);
int ag_pending_fault(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_fault *out);
int ag_resolve(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault, __u32 domain);
int ag_cancel_fault(const struct ag_endpoint *endpoint, const struct drm_aigpu_fault *fault);

int ag_upload(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range destination,
              const void *data, size_t bytes, struct ag_progress *progress);
int ag_download(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range source,
                void *data, size_t bytes, struct ag_progress *progress);
int ag_copy(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range source,
            struct drm_aigpu_range destination, __u64 bytes, __u64 *version);
int ag_fill(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range destination,
            const void *pattern, size_t width, __u64 bytes, __u64 *version);

#ifdef __cplusplus
}
#endif
#endif

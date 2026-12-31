/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_CONTROL_H
#define AIGPU_DRM_CONTROL_H

#include <aigpu/mock.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Borrowed transport, following the Linux negative errno convention. */
struct ag_endpoint {
  void *opaque;
  int (*request)(void *opaque, unsigned int command, void *payload, size_t bytes);
};

struct ag_snapshot {
  struct drm_aigpu_query device;
  __u32 visible; /* bitmap of readable slots, indexed by physical slice */
  struct drm_aigpu_slice slices[DRM_AIGPU_MAX_SLICES];
};

#define AG_ANY_SLICE 0xffffffffU

struct ag_placement {
  __u64 revision; /* zero permits retry following reconfiguration */
  __u64 minimum_queues; /* explicit required bits */
  __u64 local_bytes;
  __u64 system_bytes;
  __u32 queue_count; /* total, including required bits */
  __u32 slice; /* a fixed slot requires a nonzero revision */
};

struct ag_event_batch {
  __u64 cursor;
  __u64 skipped;
  __u32 count;
  struct drm_aigpu_event records[DRM_AIGPU_EVENT_DEPTH];
};

int ag_mock_endpoint(struct ag_mock_file *file, struct ag_endpoint *endpoint);
int ag_snapshot_read(const struct ag_endpoint *endpoint, struct ag_snapshot *out);
int ag_place(const struct ag_snapshot *snapshot, const struct ag_placement *request,
             struct drm_aigpu_context *out);
int ag_acquire(const struct ag_endpoint *endpoint, const struct ag_placement *request,
               struct drm_aigpu_context *out);
int ag_release(const struct ag_endpoint *endpoint, __u64 handle);
int ag_events_read(const struct ag_endpoint *endpoint, __u64 after, struct ag_event_batch *out);
int ag_events_ack(const struct ag_endpoint *endpoint, __u64 cursor);

#ifdef __cplusplus
}
#endif
#endif

/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_H
#define AIGPU_DRM_H

#ifdef __KERNEL__
#include <uapi/drm/drm.h>
#else
#include <drm/drm.h>
#endif

/* Experimental Linux ABI. New layouts require a separate ioctl number. */
#define DRM_AIGPU_VERSION 0x00010000U
#define DRM_AIGPU_MAX_SLICES 8U
#define DRM_AIGPU_MAX_CONTEXTS 32U
#define DRM_AIGPU_EVENT_DEPTH 64U
#define DRM_AIGPU_PAGE_BYTES 4096U
#define DRM_AIGPU_PUBLIC 0xffffffffU

/* Set the entire request to zero and initialize this prefix on every call. */
struct drm_aigpu_header {
  __u32 version;
  __u32 size;
  __u32 flags;
  __u32 reserved;
};

/* Unit masks are physical identifiers, including any fused holes. */
struct drm_aigpu_resources {
  __aligned_u64 clusters;
  __aligned_u64 cache_banks;
  __aligned_u64 channels;
  __aligned_u64 queues;
  __aligned_u64 local_bytes;
  __aligned_u64 system_bytes;
};

struct drm_aigpu_link {
  __u16 vendor;
  __u16 device;
  __u8 revision;
  __u8 max_generation;
  __u8 max_width;
  __u8 generation;
  __u8 width;
  __u8 reserved[3];
  __u16 vectors;
  __u16 active_vectors;
};

#define DRM_AIGPU_CAP_MOCK (1ULL << 0)
#define DRM_AIGPU_CAP_SLICES (1ULL << 1)
#define DRM_AIGPU_CAP_EVENTS (1ULL << 2)

struct drm_aigpu_query {
  struct drm_aigpu_header header;
  __aligned_u64 capabilities;
  __aligned_u64 layout_revision;
  struct drm_aigpu_link link;
  struct drm_aigpu_resources available;
  __u32 slices;
  __u32 page_bytes;
  __u32 max_contexts;
  __u32 event_depth;
};

struct drm_aigpu_slice_spec {
  struct drm_aigpu_resources resources;
  __u32 owner_uid; /* initial user namespace UID or DRM_AIGPU_PUBLIC */
  __u32 reserved;
};

/*
 * Administrative compare-and-exchange. All slices must be idle. A zero
 * count restores the single public slice. Unused array entries must be zero.
 * Returns the committed revision in revision.
 */
struct drm_aigpu_layout {
  struct drm_aigpu_header header;
  __aligned_u64 revision;
  __u32 count;
  __u32 reserved;
  struct drm_aigpu_slice_spec slices[DRM_AIGPU_MAX_SLICES];
};

#define DRM_AIGPU_SLICE_GET 0U
#define DRM_AIGPU_SLICE_DRAIN 1U
#define DRM_AIGPU_SLICE_RESET 2U
#define DRM_AIGPU_SLICE_RESUME 3U

#define DRM_AIGPU_SLICE_ACTIVE 1U
#define DRM_AIGPU_SLICE_DRAINING 2U
#define DRM_AIGPU_SLICE_STOPPED 3U
#define DRM_AIGPU_SLICE_FAULTED 4U

struct drm_aigpu_reservation {
  __aligned_u64 queues;
  __aligned_u64 local_bytes;
  __aligned_u64 system_bytes;
};

/* Revision guards the numeric slot against concurrent reconfiguration. */
struct drm_aigpu_slice {
  struct drm_aigpu_header header;
  __aligned_u64 revision;
  __u32 index;
  __u32 operation;
  /* output */
  struct drm_aigpu_slice_spec spec;
  struct drm_aigpu_reservation used;
  __aligned_u64 resets;
  __u32 state;
  __u32 contexts;
};

#define DRM_AIGPU_CONTEXT_CREATE 0U
#define DRM_AIGPU_CONTEXT_GET 1U
#define DRM_AIGPU_CONTEXT_DESTROY 2U

#define DRM_AIGPU_CONTEXT_READY 1U
#define DRM_AIGPU_CONTEXT_LOST 2U

/*
 * CREATE takes a revision, a slice and a reservation. Other operations
 * take only the file-private handle. Destroy is allowed after a reset.
 */
struct drm_aigpu_context {
  struct drm_aigpu_header header;
  __u32 operation;
  __u32 reserved;
  __aligned_u64 handle;
  __aligned_u64 revision;
  struct drm_aigpu_reservation reservation;
  __u32 slice;
  __u32 state;
};

#define DRM_AIGPU_EVENT_READ 0U
#define DRM_AIGPU_EVENT_ACK 1U

#define DRM_AIGPU_EVENT_LAYOUT 1U
#define DRM_AIGPU_EVENT_DRAINING 2U
#define DRM_AIGPU_EVENT_STOPPED 3U
#define DRM_AIGPU_EVENT_RESET 4U
#define DRM_AIGPU_EVENT_RESUMED 5U
#define DRM_AIGPU_EVENT_CREATED 6U
#define DRM_AIGPU_EVENT_DESTROYED 7U
#define DRM_AIGPU_EVENT_LOST 8U
#define DRM_AIGPU_EVENT_INTERRUPT 9U

/*
 * READ returns the first retained record after cursor. ACK advances the
 * poll cursor only. Reads are repeatable until the ring overwrites a slot.
 * All callers sharing a file share its poll cursor.
 */
struct drm_aigpu_event {
  struct drm_aigpu_header header;
  __u32 operation;
  __u32 reserved;
  __aligned_u64 cursor;
  /* output */
  __aligned_u64 latest;
  __aligned_u64 skipped;
  __aligned_u64 sequence;
  __aligned_u64 revision;
  __aligned_u64 context;
  __aligned_u64 value;
  __u32 slice;
  __u32 type;
};

#define DRM_AIGPU_QUERY 0x00
#define DRM_AIGPU_LAYOUT 0x01
#define DRM_AIGPU_SLICE 0x02
#define DRM_AIGPU_CONTEXT 0x03
#define DRM_AIGPU_EVENT 0x04

#define DRM_IOCTL_AIGPU_QUERY \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_QUERY, struct drm_aigpu_query)
#define DRM_IOCTL_AIGPU_LAYOUT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_LAYOUT, struct drm_aigpu_layout)
#define DRM_IOCTL_AIGPU_SLICE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_SLICE, struct drm_aigpu_slice)
#define DRM_IOCTL_AIGPU_CONTEXT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_CONTEXT, struct drm_aigpu_context)
#define DRM_IOCTL_AIGPU_EVENT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_EVENT, struct drm_aigpu_event)

#endif

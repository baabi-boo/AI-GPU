/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_MEMORY_H
#define AIGPU_DRM_MEMORY_H

#include <uapi/drm/aigpu_drm.h>

#define DRM_AIGPU_CAP_MEMORY (1ULL << 3)
#define DRM_AIGPU_CAP_LOCAL_MODEL (1ULL << 4)
#define DRM_AIGPU_CAP_GEM_SHMEM (1ULL << 5)
#define DRM_AIGPU_CAP_MANAGED (1ULL << 6)

#define DRM_AIGPU_DOMAIN_SYSTEM 1U
#define DRM_AIGPU_DOMAIN_LOCAL 2U
#define DRM_AIGPU_DOMAIN_MANAGED 3U
#define DRM_AIGPU_ACCESS_READ 1U
#define DRM_AIGPU_ACCESS_WRITE 2U

#define DRM_AIGPU_MAX_OBJECTS 64U
#define DRM_AIGPU_MAX_MAPPINGS 128U
#define DRM_AIGPU_MAX_BINDS 16U
#define DRM_AIGPU_IO_BYTES 1024U
#define DRM_AIGPU_VA_BEGIN 4096ULL
#define DRM_AIGPU_VA_END (1ULL << 47)

struct drm_aigpu_memory {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  /* output */
  __aligned_u64 revision;
  __aligned_u64 local_bytes;
  __aligned_u64 system_bytes;
  __aligned_u64 virtual_bytes;
  __aligned_u64 managed_bytes;
  __aligned_u64 max_managed_bytes;
  __aligned_u64 max_object_bytes;
  __aligned_u64 max_resident_bytes;
  __aligned_u64 max_virtual_bytes;
  __aligned_u64 max_transfer_bytes;
  __aligned_u64 read_bytes;
  __aligned_u64 written_bytes;
  __aligned_u64 fault_count;
  __aligned_u64 migrated_bytes;
  __u32 objects;
  __u32 mappings;
  __u32 table_pages;
  __u32 reserved;
};

#define DRM_AIGPU_BO_CREATE 0U
#define DRM_AIGPU_BO_GET 1U
#define DRM_AIGPU_BO_DESTROY 2U
#define DRM_AIGPU_BO_SEAL 3U

/*
 * Private object handles are scoped to one context and never recycled.
 * CREATE takes domain and bytes. GET, DESTROY and SEAL take a handle.
 * SEAL makes the object permanently read-only and requires no writers.
 */
struct drm_aigpu_bo {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 handle;
  __aligned_u64 bytes;
  __u32 operation;
  __u32 domain;
  /* output */
  __aligned_u64 version;
  __aligned_u64 mapped_bytes;
  __u32 access;
  __u32 reserved;
};

#define DRM_AIGPU_BIND_MAP 0U
#define DRM_AIGPU_BIND_UNMAP 1U
#define DRM_AIGPU_BIND_PROTECT 2U

struct drm_aigpu_binding {
  __aligned_u64 address;
  __aligned_u64 bytes;
  __aligned_u64 object;
  __aligned_u64 offset;
  __u32 operation;
  __u32 access;
};

/* All actions use page-aligned ranges. Apply in order, publish together.
 * Revision must match the current context table and is updated on success. */
struct drm_aigpu_bind {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 revision;
  __u32 count;
  __u32 reserved;
  struct drm_aigpu_binding actions[DRM_AIGPU_MAX_BINDS];
};

#define DRM_AIGPU_VM_INDEX 0U
#define DRM_AIGPU_VM_ADDRESS 1U

#define DRM_AIGPU_MARK_ACCESSED (1U << 0)
#define DRM_AIGPU_MARK_DIRTY (1U << 1)

/* INDEX enumerates coalesced mappings in address order. ADDRESS walks
 * a single translation with optional access checks. Neither marks pages. */
struct drm_aigpu_translation {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 revision;
  __aligned_u64 address;
  __u32 operation;
  __u32 index;
  __u32 access;
  __u32 reserved;
  /* output */
  struct drm_aigpu_binding mapping;
  __aligned_u64 offset;
  __aligned_u64 version;
  __u32 domain;
  __u32 marks;
};

#define DRM_AIGPU_TRANSFER_UPLOAD 0U
#define DRM_AIGPU_TRANSFER_DOWNLOAD 1U
#define DRM_AIGPU_TRANSFER_COPY 2U
#define DRM_AIGPU_TRANSFER_FILL 3U

/* Object zero names the virtual address space. A nonzero version is a
 * compare guard against the named object's data version or VM revision. */
struct drm_aigpu_range {
  __aligned_u64 object;
  __aligned_u64 offset;
  __aligned_u64 version;
};

/*
 * UPLOAD and DOWNLOAD use data[0..bytes). COPY snapshots all source
 * bytes before any destination write. FILL repeats the first width
 * bytes in data. No user pointers cross this interface.
 */
struct drm_aigpu_transfer {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  struct drm_aigpu_range source;
  struct drm_aigpu_range destination;
  __aligned_u64 bytes;
  __u32 operation;
  __u32 width;
  __u8 data[DRM_AIGPU_IO_BYTES];
};

#define DRM_AIGPU_RESIDENCY_GET 0U
#define DRM_AIGPU_RESIDENCY_PREFETCH 1U
#define DRM_AIGPU_RESIDENCY_DISCARD 2U
#define DRM_AIGPU_RESIDENCY_CLEAR_MARKS 3U
#define DRM_AIGPU_RESIDENCY_PAGES 256U

/* Managed buffer ranges are page aligned. PREFETCH commits zeroed
 * pages or moves existing contents to the requested domain. DISCARD
 * explicitly releases contents. CLEAR_MARKS reports the previous bits.
 * Bit i refers to page i relative to offset. A nonzero version
 * requires the object's current data version. Success returns it. */
struct drm_aigpu_residency {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 object;
  __aligned_u64 offset;
  __aligned_u64 bytes;
  __u32 operation;
  __u32 domain;
  __aligned_u64 version;
  __aligned_u64 system[4];
  __aligned_u64 local[4];
  __aligned_u64 accessed[4];
  __aligned_u64 dirty[4];
};

#define DRM_AIGPU_FAULT_GET 0U
#define DRM_AIGPU_FAULT_RESOLVE 1U
#define DRM_AIGPU_FAULT_CANCEL 2U

#define DRM_AIGPU_EVENT_FAULT 10U
#define DRM_AIGPU_EVENT_RESOLVED 11U
#define DRM_AIGPU_EVENT_CANCELED 12U

/* A context has at most one pending residency miss. A virtual fault
 * records the faulting byte address and revision. Both fields are
 * zero for direct object transfers. Replies require the exact ticket. */
struct drm_aigpu_fault {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 ticket;
  __u32 operation;
  __u32 domain;
  /* output */
  __aligned_u64 object;
  __aligned_u64 page_offset;
  __aligned_u64 address;
  __aligned_u64 revision;
  __aligned_u64 repeats;
  __u32 access;
  __u32 reserved;
};

#define DRM_AIGPU_MEMORY 0x05
#define DRM_AIGPU_BO 0x06
#define DRM_AIGPU_BIND 0x07
#define DRM_AIGPU_TRANSLATE 0x08
#define DRM_AIGPU_TRANSFER 0x09
#define DRM_AIGPU_RESIDENCY 0x0a
#define DRM_AIGPU_FAULT 0x0b

#define DRM_IOCTL_AIGPU_MEMORY \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_MEMORY, struct drm_aigpu_memory)
#define DRM_IOCTL_AIGPU_BO \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_BO, struct drm_aigpu_bo)
#define DRM_IOCTL_AIGPU_BIND \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_BIND, struct drm_aigpu_bind)
#define DRM_IOCTL_AIGPU_TRANSLATE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_TRANSLATE, struct drm_aigpu_translation)
#define DRM_IOCTL_AIGPU_TRANSFER \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_TRANSFER, struct drm_aigpu_transfer)
#define DRM_IOCTL_AIGPU_RESIDENCY \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_RESIDENCY, struct drm_aigpu_residency)
#define DRM_IOCTL_AIGPU_FAULT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_FAULT, struct drm_aigpu_fault)

#endif

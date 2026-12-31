/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_MEMORY_INTERNAL_H
#define AIGPU_MEMORY_INTERNAL_H

#include "../common/internal.h"
#include <uapi/drm/aigpu_memory.h>
#include <uapi/drm/aigpu_tier.h>

#define AG_OBJECT_LIMIT (16ULL << 20)
#define AG_RESIDENT_LIMIT (32ULL << 20)
#define AG_VIRTUAL_LIMIT (64ULL << 20)
#define AG_MANAGED_LIMIT (64ULL << 20)
#define AG_DEVICE_LIMIT (64ULL << 20)
#define AG_TRANSFER_LIMIT (16ULL << 20)
#define AG_TABLE_LIMIT 512U
#define AG_TABLE_DEVICE_LIMIT 2048U
#define AG_RW (DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE)

#ifdef __KERNEL__
#include <linux/slab.h>
static inline void *ag_zeroed(size_t bytes) {
  return kvzalloc(bytes, GFP_KERNEL_ACCOUNT);
}

static inline void ag_delete(void *storage) {
  kvfree(storage);
}
#else
#include <stdlib.h>
static inline void *ag_zeroed(size_t bytes) {
  return calloc(1, bytes);
}

static inline void ag_delete(void *storage) {
  free(storage);
}
#endif

struct ag_backing {
  __u8 *data;
  void *owner;
};

struct ag_saved;

struct ag_page {
  struct ag_backing storage;
  struct ag_saved *saved;
  __u64 stamp;
  struct drm_aigpu_advice advice;
  __u32 domain;
  __u32 marks;
};

struct ag_object {
  struct ag_page *pages;
  struct ag_backing storage;
  __u64 handle;
  __u64 version;
  __u64 bytes;
  __u64 mapped;
  __u64 writable;
  __u32 domain;
  __u32 access;
  __u32 slot;
};

struct ag_mapping {
  __u64 address;
  __u64 bytes;
  __u64 offset;
  struct ag_object *object;
  __u32 access;
};

struct ag_view {
  __u32 count;
  __u64 bytes;
  struct ag_mapping entries[DRM_AIGPU_MAX_MAPPINGS];
};

struct ag_pt_page {
  __u64 entries[512];
};

struct ag_table {
  __u32 count;
  struct ag_pt_page *nodes[AG_TABLE_LIMIT];
};

/* Only the addressing information of a stalled transfer is retained.
 * The service path never needs the original upload or fill payload. */
struct ag_fault_work {
  struct drm_aigpu_range source;
  struct drm_aigpu_range destination;
  __u64 bytes;
  __u64 revision;
  __u32 operation;
};

struct ag_fault {
  struct ag_fault_work work;
  __u64 ticket;
  __u64 object;
  __u64 offset;
  __u64 address;
  __u64 revision;
  __u64 repeats;
  __u32 access;
};

struct ag_scheduler;

struct ag_cache_state {
  __u64 stamp;
  __u64 saved_bytes;
  __u64 encoded_bytes;
  __u64 evicted_bytes;
  __u64 restored_bytes;
  __u64 discarded_bytes;
  __u64 total_encoded;
};

struct ag_space {
  struct ag_cache_state cache;
  struct ag_scheduler *scheduler;
  struct ag_file *file;
  struct ag_context *context;
  struct ag_view *view;
  struct ag_table *table;
  struct ag_object *objects[DRM_AIGPU_MAX_OBJECTS];
  struct ag_fault fault;
  __u64 fault_count;
  __u64 migrated_bytes;
  __u64 managed;
  __u64 local;
  __u64 system;
  __u64 revision;
  __u64 read_bytes;
  __u64 written_bytes;
  __u32 object_count;
};

struct ag_walk {
  struct ag_object *object;
  __u64 offset;
  __u64 *entry;
  __u32 access;
};

static inline bool ag_range_valid(__u64 offset, __u64 bytes, __u64 capacity) {
  return bytes && offset < capacity && bytes <= capacity - offset;
}

static inline bool ag_user_range(__u64 address, __u64 bytes) {
  return address >= DRM_AIGPU_VA_BEGIN && ag_range_valid(address, bytes, DRM_AIGPU_VA_END);
}

static inline bool ag_permissions(__u32 access) {
  return access == DRM_AIGPU_ACCESS_READ || access == AG_RW;
}

static inline __u64 ag_saturate_add(__u64 value, __u64 increment) {
  return value > AG_MAX_U64 - increment ? AG_MAX_U64 : value + increment;
}

int ag_storage_create(struct ag_device *device, __u32 domain, __u64 bytes,
                      struct ag_backing *backing);
void ag_storage_release(struct ag_backing *backing);
int ag_open_space(struct ag_file *file, __u64 handle, struct ag_space **out);
void ag_clear_space(struct ag_context *context);
int ag_space_query(struct ag_file *file, struct drm_aigpu_memory *request);
int ag_object_command(struct ag_file *file, struct drm_aigpu_bo *request);
struct ag_object *ag_object_find(struct ag_space *space, __u64 handle);
int ag_bind_command(struct ag_file *file, struct drm_aigpu_bind *request);
int ag_translate_command(struct ag_file *file, struct drm_aigpu_translation *request);
int ag_object_path(struct ag_space *space, const struct drm_aigpu_range *range,
                   __u64 bytes, __u32 access, struct ag_object **out);
int ag_transfer_command(struct ag_file *file, struct drm_aigpu_transfer *request);
int ag_transfer(struct ag_space *space, struct drm_aigpu_transfer *request);
int ag_table_build(const struct ag_view *view, __u32 limit, struct ag_table **out);
void ag_table_destroy(struct ag_table *table);
int ag_walk_page(const struct ag_space *space, __u64 address, __u32 access, struct ag_walk *result);
__u32 ag_page_marks(const struct ag_walk *walk);
void ag_mark_page(const struct ag_walk *walk, bool write);
void ag_forget_managed(struct ag_space *space, struct ag_object *object);
int ag_fault_command(struct ag_file *file, struct drm_aigpu_fault *request);
int ag_raise_fault(struct ag_space *space, const struct ag_object *object, __u64 offset,
                   __u64 address, __u32 access);
void ag_complete_fault(struct ag_space *space, bool resolved);
int ag_residency_command(struct ag_file *file, struct drm_aigpu_residency *request);
int ag_set_residency(struct ag_space *space, struct ag_object *object, __u64 offset,
                     __u64 bytes, __u32 domain);
int ag_memory_verify(const struct ag_device *device);

#endif

/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_MEMORY_FIXTURE_H
#define AIGPU_MEMORY_FIXTURE_H

#include "fixture.h"
#include <aigpu/memory.h>

#define PAGE 4096U
#define READ DRM_AIGPU_ACCESS_READ
#define WRITE DRM_AIGPU_ACCESS_WRITE
#define RW (READ | WRITE)
#define LOCAL DRM_AIGPU_DOMAIN_LOCAL
#define SYSTEM DRM_AIGPU_DOMAIN_SYSTEM
#define MANAGED DRM_AIGPU_DOMAIN_MANAGED

struct arena {
  struct ag_mock_device *device;
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  __u64 context;
};

static inline struct arena arena_with_lanes(__u64 local, __u64 system, __u64 lanes) {
  struct arena result;
  struct drm_aigpu_context context = create(1, 0, lanes);

  result.device = probe();
  result.file = client(result.device, 100, 1);
  result.endpoint = bind_client(result.file);
  context.reservation.local_bytes = local;
  context.reservation.system_bytes = system;
  CHECK(!CALL(result.file, CONTEXT, context));
  result.context = context.handle;
  return result;
}

static inline struct arena arena_open(__u64 local, __u64 system) {
  return arena_with_lanes(local, system, 1);
}

static inline void arena_close(struct arena arena) {
  CHECK(!ag_mock_audit(arena.device));
  CHECK(!ag_release(&arena.endpoint, arena.context));
  CHECK(!ag_mock_audit(arena.device));
  CHECK(!ag_mock_close(arena.file));
  CHECK(!ag_mock_destroy(arena.device));
}

static inline __u64 allocate(struct arena arena, __u32 domain, __u64 bytes) {
  struct drm_aigpu_bo record;

  CHECK(!ag_buffer_new(&arena.endpoint, arena.context, domain, bytes, &record));
  CHECK(record.handle && record.version == 1 && record.domain == domain);
  CHECK(!record.mapped_bytes && record.bytes == bytes && record.access == RW);
  return record.handle;
}

static inline struct drm_aigpu_range range(__u64 object, __u64 offset, __u64 version) {
  struct drm_aigpu_range range = {object, offset, version};

  return range;
}

static inline struct drm_aigpu_binding map(__u64 address, __u64 bytes, __u64 object, __u64 offset,
                                           __u32 access) {
  struct drm_aigpu_binding entry = {address, bytes, object, offset, DRM_AIGPU_BIND_MAP, access};

  return entry;
}

static inline struct drm_aigpu_binding unmap(__u64 address, __u64 bytes) {
  struct drm_aigpu_binding entry = {address, bytes, 0, 0, DRM_AIGPU_BIND_UNMAP, 0};

  return entry;
}

static inline struct drm_aigpu_binding protect(__u64 address, __u64 bytes, __u32 access) {
  struct drm_aigpu_binding entry = {address, bytes, 0, 0, DRM_AIGPU_BIND_PROTECT, access};

  return entry;
}

static inline int apply(struct arena arena, __u64 *revision, struct drm_aigpu_binding action) {
  return ag_vm_apply(&arena.endpoint, arena.context, revision, &action, 1);
}

static inline struct drm_aigpu_translation lookup(struct arena arena, __u64 revision,
                                                   __u64 address, __u32 access, int expected) {
  struct drm_aigpu_translation result;

  INIT(result);
  result.context = arena.context;
  result.revision = revision;
  result.operation = DRM_AIGPU_VM_ADDRESS;
  result.address = address;
  result.access = access;
  CHECK(CALL(arena.file, TRANSLATE, result) == expected);
  return result;
}

static inline struct drm_aigpu_memory accounting(struct arena arena) {
  struct drm_aigpu_memory result;

  CHECK(!ag_memory_info(&arena.endpoint, arena.context, &result));
  CHECK(!ag_mock_audit(arena.device));
  return result;
}

static inline void put(struct arena arena, struct drm_aigpu_range destination,
                       const void *data, size_t bytes) {
  struct ag_progress progress;

  CHECK(!ag_upload(&arena.endpoint, arena.context, destination, data, bytes, &progress));
  CHECK(progress.completed == bytes && progress.version);
}

static inline void get(struct arena arena, struct drm_aigpu_range source, void *data, size_t bytes) {
  struct ag_progress progress;

  CHECK(!ag_download(&arena.endpoint, arena.context, source, data, bytes, &progress));
  CHECK(progress.completed == bytes && progress.version);
}

#endif

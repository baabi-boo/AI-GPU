// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"

static void lifetime(void) {
  struct arena arena = arena_open(2 * PAGE, 3 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  struct drm_aigpu_memory limits = accounting(arena);
  struct drm_aigpu_query query;
  struct drm_aigpu_bo bo;
  __u64 device;
  __u64 host;
  __u64 recycled;
  __u64 revision = limits.revision;
  unsigned char bytes[PAGE];
  unsigned int i;

  INIT(query);
  CHECK(!CALL(arena.file, QUERY, query));
  CHECK(query.capabilities & DRM_AIGPU_CAP_MEMORY);
  CHECK(query.capabilities & DRM_AIGPU_CAP_LOCAL_MODEL);
  CHECK(query.capabilities & DRM_AIGPU_CAP_MANAGED);
  CHECK(!(query.capabilities & DRM_AIGPU_CAP_GEM_SHMEM));
  CHECK(!limits.local_bytes && !limits.system_bytes && !limits.managed_bytes);
  CHECK(!limits.objects && !limits.table_pages && !limits.mappings && revision == 1);
  CHECK(ag_buffer_new(ep, ctx, 0, PAGE, &bo) == -EINVAL);
  CHECK(ag_buffer_new(ep, ctx, SYSTEM, 0, &bo) == -EINVAL);
  CHECK(ag_buffer_new(ep, ctx, LOCAL, 3 * PAGE - 1, &bo) == -EINVAL);
  CHECK(ag_buffer_new(ep, ctx, SYSTEM, limits.max_object_bytes + PAGE, &bo) == -E2BIG);
  device = allocate(arena, LOCAL, 2 * PAGE);
  host = allocate(arena, SYSTEM, 3 * PAGE);
  CHECK(device != host);
  CHECK(ag_buffer_new(ep, ctx, LOCAL, PAGE, &bo) == -EDQUOT);
  CHECK(ag_buffer_new(ep, ctx, SYSTEM, PAGE, &bo) == -EDQUOT);
  CHECK(accounting(arena).local_bytes == 2 * PAGE);
  memset(bytes, 0x5a, sizeof(bytes));
  put(arena, range(device, PAGE, 1), bytes, PAGE);
  CHECK(!ag_buffer_delete(ep, ctx, device));
  CHECK(ag_buffer_delete(ep, ctx, device) == -ENOENT);
  recycled = allocate(arena, LOCAL, 2 * PAGE);
  CHECK(recycled > device && recycled > host);
  CHECK(ag_buffer_info(ep, ctx, device, &bo) == -ENOENT);
  get(arena, range(recycled, PAGE, 1), bytes, PAGE);
  for (i = 0; i < PAGE; ++i) {
    CHECK(!bytes[i]);
  }

  CHECK(!apply(arena, &revision, map(PAGE, 2 * PAGE, host, PAGE, RW)));
  CHECK(!apply(arena, &revision, map(3 * PAGE, 2 * PAGE, host, PAGE, READ)));
  CHECK(!ag_buffer_info(ep, ctx, host, &bo));
  CHECK(bo.bytes == 3 * PAGE && bo.mapped_bytes == 4 * PAGE && bo.access == RW);
  CHECK(ag_buffer_seal(ep, ctx, host) == -EBUSY);
  CHECK(ag_buffer_delete(ep, ctx, host) == -EBUSY);
  CHECK(!apply(arena, &revision, protect(PAGE, PAGE, READ)));
  CHECK(ag_buffer_seal(ep, ctx, host) == -EBUSY);
  CHECK(!apply(arena, &revision, unmap(2 * PAGE, PAGE)));
  CHECK(!ag_buffer_seal(ep, ctx, host));
  CHECK(!ag_buffer_seal(ep, ctx, host));
  CHECK(!ag_buffer_info(ep, ctx, host, &bo));
  CHECK(bo.access == READ && bo.mapped_bytes == 3 * PAGE);
  CHECK(apply(arena, &revision, map(2 * PAGE, PAGE, host, 0, RW)) == -EACCES);
  CHECK(apply(arena, &revision, protect(PAGE, PAGE, RW)) == -EACCES);
  CHECK(ag_fill(ep, ctx, range(host, 0, 0), bytes, 1, 1, NULL) == -EACCES);
  CHECK(accounting(arena).virtual_bytes == 3 * PAGE);
  CHECK(!apply(arena, &revision, unmap(PAGE, PAGE)));
  CHECK(!apply(arena, &revision, unmap(3 * PAGE, 2 * PAGE)));
  CHECK(!ag_buffer_delete(ep, ctx, host));
  CHECK(!accounting(arena).system_bytes && accounting(arena).objects == 1);
  arena_close(arena);
}

static void isolation(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_mock_file *other = client(arena.device, 100, 1);
  struct ag_endpoint peer = bind_client(other);
  struct drm_aigpu_context second = create(1, 0, 2);
  struct drm_aigpu_context third = create(1, 0, 4);
  struct drm_aigpu_slice reset;
  struct drm_aigpu_bo bo;
  struct drm_aigpu_memory usage;
  __u64 host = allocate(arena, SYSTEM, PAGE);
  __u64 revision = 1;

  CHECK(!CALL(other, CONTEXT, second));
  CHECK(!CALL(arena.file, CONTEXT, third));
  CHECK(ag_memory_info(&peer, arena.context, &usage) == -ENOENT);
  CHECK(ag_buffer_info(&peer, arena.context, host, &bo) == -ENOENT);
  CHECK(ag_buffer_info(&peer, second.handle, host, &bo) == -ENOENT);
  CHECK(ag_buffer_seal(&arena.endpoint, third.handle, host) == -ENOENT);
  CHECK(ag_buffer_delete(&arena.endpoint, third.handle, host) == -ENOENT);
  CHECK(!ag_buffer_new(&peer, second.handle, SYSTEM, PAGE, &bo));
  CHECK(bo.handle && bo.handle != host);
  CHECK(apply(arena, &revision, map(PAGE, PAGE, bo.handle, 0, RW)) == -ENOENT);
  CHECK(!apply(arena, &revision, map(PAGE, PAGE, host, 0, RW)));
  CHECK(!ag_mock_close(other));
  CHECK(!ag_mock_audit(arena.device));

  INIT(reset);
  reset.operation = DRM_AIGPU_SLICE_RESET;
  reset.revision = 1;
  CHECK(!CALL(arena.file, SLICE, reset));
  CHECK(ag_memory_info(&arena.endpoint, arena.context, &usage) == -EIO);
  CHECK(ag_buffer_delete(&arena.endpoint, arena.context, host) == -EIO);
  CHECK(ag_buffer_new(&arena.endpoint, third.handle, SYSTEM, PAGE, &bo) == -EIO);
  CHECK(apply(arena, &revision, unmap(PAGE, PAGE)) == -EIO);
  CHECK(!ag_release(&arena.endpoint, third.handle));
  arena_close(arena);
}

static void limits(void) {
  struct arena arena = arena_open(64ULL << 20, 64ULL << 20);
  struct drm_aigpu_memory info = accounting(arena);
  struct drm_aigpu_bo bo;
  struct drm_aigpu_context other = create(1, 0, 2);
  struct drm_aigpu_context extra = create(1, 0, 4);
  __u64 size = info.max_object_bytes;
  __u64 one;
  __u64 context;
  unsigned int i;

  CHECK(size == 16ULL << 20 && info.max_resident_bytes == 2 * size);
  other.reservation.local_bytes = 2 * size;
  CHECK(!CALL(arena.file, CONTEXT, other));
  CHECK(!CALL(arena.file, CONTEXT, extra));
  one = allocate(arena, SYSTEM, size);
  allocate(arena, LOCAL, size);
  CHECK(ag_buffer_new(&arena.endpoint, arena.context, LOCAL, PAGE, &bo) == -ENOSPC);
  CHECK(!ag_buffer_new(&arena.endpoint, other.handle, LOCAL, size, &bo));
  CHECK(!ag_buffer_new(&arena.endpoint, other.handle, LOCAL, size, &bo));
  CHECK(ag_buffer_new(&arena.endpoint, extra.handle, SYSTEM, PAGE, &bo) == -ENOSPC);
  CHECK(!ag_buffer_delete(&arena.endpoint, arena.context, one));
  CHECK(!ag_buffer_new(&arena.endpoint, extra.handle, SYSTEM, PAGE, &bo));
  CHECK(!ag_release(&arena.endpoint, other.handle));
  CHECK(!ag_release(&arena.endpoint, extra.handle));
  CHECK(accounting(arena).local_bytes == size);
  arena_close(arena);

  arena = arena_open(256 * PAGE, PAGE);
  context = arena.context;
  one = allocate(arena, LOCAL, PAGE);
  for (i = 1; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    allocate(arena, LOCAL, PAGE);
  }
  CHECK(ag_buffer_new(&arena.endpoint, context, LOCAL, PAGE, &bo) == -EMFILE);
  CHECK(!ag_buffer_delete(&arena.endpoint, context, one));
  CHECK(allocate(arena, LOCAL, PAGE) > one);
  CHECK(accounting(arena).objects == DRM_AIGPU_MAX_OBJECTS);
  arena_close(arena);
}

int main(void) {
  lifetime();
  isolation();
  limits();
  return pass("buffer admission, sealing, private ownership and teardown");
}

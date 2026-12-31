// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"

static void edges(void) {
  struct arena arena = arena_open(PAGE, 16U << 20);
  __u64 handle = allocate(arena, SYSTEM, 16U << 20);
  const __u64 boundaries[] = {1ULL << 21, 1ULL << 30, 1ULL << 39};
  struct drm_aigpu_binding edits[4];
  struct drm_aigpu_translation left, right;
  struct drm_aigpu_bind invalid;
  struct ag_vm_snapshot snapshot;
  __u64 near_end = DRM_AIGPU_VA_END - PAGE;
  __u64 tail = (16U << 20) - PAGE;
  __u64 revision = 1;
  __u64 stale = 1;
  unsigned int i;

  lookup(arena, 1, PAGE, 0, -EFAULT);
  for (i = 0; i < 3; ++i) {
    edits[i] = map(boundaries[i] - PAGE, 2 * PAGE, handle, i * PAGE, RW);
  }
  edits[3] = map(near_end, PAGE, handle, tail, READ);
  CHECK(!ag_vm_apply(&arena.endpoint, arena.context, &revision, edits, 4));
  CHECK(revision == 2);
  for (i = 0; i < 3; ++i) {
    left = lookup(arena, revision, boundaries[i] - 1, RW, 0);
    right = lookup(arena, revision, boundaries[i], READ, 0);
    CHECK(left.offset == (i + 1) * PAGE - 1 && right.offset == left.offset + 1);
    CHECK(left.mapping.object == handle && left.index == i && right.index == i);
    CHECK(left.domain == SYSTEM && !left.marks && !right.marks);
    lookup(arena, revision, boundaries[i] + PAGE, 0, -EFAULT);
  }
  CHECK(lookup(arena, revision, near_end + PAGE - 1, READ, 0).offset == (16U << 20) - 1);
  lookup(arena, revision, near_end, WRITE, -EACCES);
  lookup(arena, stale, near_end, READ, -ESTALE);
  lookup(arena, revision, DRM_AIGPU_VA_END, 0, -EFAULT);
  lookup(arena, revision, UINT64_MAX, 0, -EFAULT);
  lookup(arena, revision, 0, READ, -EFAULT);
  CHECK(!ag_vm_read(&arena.endpoint, arena.context, &snapshot));
  CHECK(snapshot.memory.mappings == 4 && snapshot.memory.virtual_bytes == 7 * PAGE);
  CHECK(!memcmp(snapshot.mappings, edits, sizeof(edits)));
  CHECK(!ag_vm_check(&snapshot, near_end + 2, PAGE - 2, READ));
  CHECK(ag_vm_check(&snapshot, near_end, PAGE, RW) == -EACCES);
  CHECK(ag_vm_check(&snapshot, near_end, PAGE + 1, READ) == -EFAULT);

  CHECK(apply(arena, &stale, edits[0]) == -ESTALE && stale == 1);
  CHECK(apply(arena, &revision, map(PAGE, 0, handle, 0, RW)) == -EINVAL);
  CHECK(apply(arena, &revision, map(0, PAGE, handle, 0, RW)) == -EINVAL);
  CHECK(apply(arena, &revision, map(near_end, 2 * PAGE, handle, 0, RW)) == -EINVAL);
  CHECK(apply(arena, &revision, map(PAGE, PAGE, handle, 1, RW)) == -EINVAL);
  CHECK(apply(arena, &revision, map(PAGE, PAGE, handle, 0, WRITE)) == -EINVAL);
  CHECK(apply(arena, &revision, map(PAGE, PAGE, handle, UINT64_MAX - PAGE + 1, RW)) == -ERANGE);
  CHECK(apply(arena, &revision, map(PAGE, 2 * PAGE, handle, tail, RW)) == -ERANGE);
  INIT(invalid);
  invalid.context = arena.context;
  invalid.revision = revision;
  invalid.count = 1;
  invalid.actions[0] = unmap(near_end, PAGE);
  invalid.actions[1] = edits[3];
  CHECK(CALL(arena.file, BIND, invalid) == -EINVAL);
  CHECK(accounting(arena).revision == revision);
  arena_close(arena);
}

static void edits(void) {
  struct arena arena = arena_open(12 * PAGE, 12 * PAGE);
  __u64 a = allocate(arena, LOCAL, 12 * PAGE);
  __u64 b = allocate(arena, SYSTEM, 12 * PAGE);
  __u64 revision = 1;
  struct drm_aigpu_binding edits[] = {
    map(PAGE, 8 * PAGE, a, 4 * PAGE, RW),
    protect(3 * PAGE, 4 * PAGE, READ),
    unmap(4 * PAGE, 2 * PAGE),
    map(4 * PAGE, 2 * PAGE, b, PAGE, RW),
  };
  struct drm_aigpu_binding reverse[] = {
    unmap(4 * PAGE, 2 * PAGE),
    map(4 * PAGE, 2 * PAGE, a, 7 * PAGE, READ),
    protect(3 * PAGE, 4 * PAGE, RW),
    map(8 * PAGE, 2 * PAGE, b, 0, RW),
  };
  struct ag_vm_snapshot before, after;

  CHECK(!ag_vm_apply(&arena.endpoint, arena.context, &revision, edits, 4));
  CHECK(!ag_vm_read(&arena.endpoint, arena.context, &before));
  CHECK(before.memory.mappings == 5 && before.memory.table_pages == 4);
  CHECK(before.mappings[2].object == b && before.mappings[3].offset == 9 * PAGE);
  CHECK(!ag_vm_check(&before, PAGE, 8 * PAGE, READ));
  CHECK(ag_vm_check(&before, PAGE, 8 * PAGE, WRITE) == -EACCES);
  CHECK(!ag_vm_check(&before, 4 * PAGE, 2 * PAGE, WRITE));
  CHECK(ag_vm_apply(&arena.endpoint, arena.context, &revision, reverse, 4) == -EEXIST);
  CHECK(revision == 2);
  CHECK(!ag_vm_read(&arena.endpoint, arena.context, &after));
  CHECK(!memcmp(&before, &after, sizeof(before)));
  CHECK(!ag_vm_apply(&arena.endpoint, arena.context, &revision, reverse, 3));
  CHECK(!ag_vm_read(&arena.endpoint, arena.context, &after));
  CHECK(after.memory.mappings == 1 && !memcmp(&after.mappings[0], &edits[0], sizeof(edits[0])));
  CHECK(!ag_buffer_delete(&arena.endpoint, arena.context, b));
  CHECK(!apply(arena, &revision, unmap(2 * PAGE, 2 * PAGE)));
  CHECK(apply(arena, &revision, unmap(PAGE, 7 * PAGE)) == -EFAULT);
  CHECK(apply(arena, &revision, protect(PAGE, 7 * PAGE, READ)) == -EFAULT);
  CHECK(lookup(arena, revision, PAGE, WRITE, 0).offset == 4 * PAGE);
  CHECK(lookup(arena, revision, 4 * PAGE, WRITE, 0).offset == 7 * PAGE);
  CHECK(accounting(arena).virtual_bytes == 6 * PAGE);
  arena_close(arena);
}

struct race {
  struct arena arena;
  __u64 revision;
  unsigned int changes;
};

static int interpose(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct race *race = opaque;
  int rc;

  if (race->changes && (command == DRM_IOCTL_AIGPU_TRANSLATE || command == DRM_IOCTL_AIGPU_BIND)) {
    --race->changes;
    rc = apply(race->arena, &race->revision, protect(4 * PAGE, PAGE, READ));
    CHECK(!rc);
  }
  return ag_mock_ioctl(race->arena.file, command, payload, bytes);
}

static void placement(void) {
  struct arena arena = arena_open(8 * PAGE, 0);
  struct ag_gap gap = {PAGE, 30 * PAGE, 2 * PAGE, 4 * PAGE, PAGE, 2 * PAGE, 0};
  struct ag_vm_snapshot snapshot;
  __u64 a = allocate(arena, LOCAL, 8 * PAGE);
  __u64 revision = 0;
  __u64 address = 0;
  struct race race = {arena, 2, 2};
  struct ag_endpoint guarded = {&race, interpose};

  CHECK(!ag_vm_insert(&arena.endpoint, arena.context, a, PAGE, RW, &gap, &address, &revision));
  CHECK(revision == 2 && address == 4 * PAGE);
  CHECK(!ag_vm_read(&guarded, arena.context, &snapshot));
  CHECK(!race.changes && snapshot.memory.revision == 4);
  CHECK(!ag_vm_gap(&snapshot, &gap, &address));
  CHECK(address == 8 * PAGE);
  gap.high = 1;
  CHECK(!ag_vm_insert(&guarded, arena.context, a, 2 * PAGE, RW, &gap, &address, &revision));
  CHECK(address == 24 * PAGE && revision == 5);
  race.revision = revision;
  race.changes = 1000;
  CHECK(ag_vm_read(&guarded, arena.context, &snapshot) == -EAGAIN);
  CHECK(snapshot.memory.revision == 4);
  CHECK(!ag_vm_read(&arena.endpoint, arena.context, &snapshot));
  CHECK(!ag_vm_gap(&snapshot, &gap, &address));
  CHECK(address == 20 * PAGE);
  gap.bytes = 17 * PAGE;
  CHECK(ag_vm_gap(&snapshot, &gap, &address) == -ENOSPC);
  gap.bytes = PAGE;
  gap.alignment = 3 * PAGE;
  CHECK(ag_vm_gap(&snapshot, &gap, &address) == -EINVAL);
  gap.alignment = 1ULL << 63;
  CHECK(ag_vm_gap(&snapshot, &gap, &address) == -ENOSPC);
  gap.alignment = PAGE;
  snapshot.mappings[0].access = WRITE;
  CHECK(ag_vm_gap(&snapshot, &gap, &address) == -EINVAL);
  arena_close(arena);
}

static uint32_t random_word(uint32_t *state) {
  uint32_t x = *state;
  x ^= x << 13;
  x ^= x >> 17;
  x ^= x << 5;
  return *state = x;
}

static void differential(void) {
  enum { pages = 65, iterations = 6500 };
  struct arena arena = arena_open(128 * PAGE, 0);
  __u64 a = allocate(arena, LOCAL, 128 * PAGE);
  __u64 revision = 1;
  __u64 base = (1ULL << 39) - 29 * PAGE;
  unsigned int offsets[pages] = {0};
  unsigned int access[pages] = {0};
  uint32_t state = 163555321;
  unsigned int n;

  for (n = 0; n < iterations; ++n) {
    unsigned int start = random_word(&state) % pages;
    unsigned int count = 1 + random_word(&state) % 8;
    unsigned int offset = random_word(&state) % 90;
    unsigned int flags = (random_word(&state) & 1) ? RW : READ;
    unsigned int operation = random_word(&state) % 3;
    __u64 address = base + start * PAGE;
    __u64 old = revision;
    struct drm_aigpu_binding action;
    unsigned int i;
    int expected = 0;

    if (start + count > pages) {
      count = pages - start;
    }
    for (i = start; i < start + count; ++i) {
      if (!operation && access[i]) {
        expected = -EEXIST;
      }
      if (operation && !access[i]) {
        expected = -EFAULT;
      }
    }
    if (!operation) {
      action = map(address, PAGE * count, a, PAGE * offset, flags);
    } else if (operation == 1) {
      action = unmap(address, PAGE * count);
    } else {
      action = protect(address, PAGE * count, flags);
    }
    CHECK(apply(arena, &revision, action) == expected);
    CHECK(revision == old + !expected);
    if (!expected) {
      for (i = start; i < start + count; ++i) {
        access[i] = operation == 1 ? 0 : flags;
        if (!operation) {
          offsets[i] = offset + i - start;
        }
      }
    }
    for (i = 0; i < pages; ++i) {
      unsigned int low = random_word(&state) % PAGE;
      __u64 location = base + i * PAGE + low;
      unsigned int need = (random_word(&state) & 1) ? WRITE : READ;
      int rc = !access[i] ? -EFAULT : (need & ~access[i]) ? -EACCES : 0;
      struct drm_aigpu_translation result = lookup(arena, revision, location, need, rc);

      if (!rc) {
        CHECK(result.mapping.object == a && result.mapping.access == access[i]);
        CHECK(result.offset == offsets[i] * PAGE + low);
      }
    }
    if (n % 50 == 0) {
      CHECK(!ag_mock_audit(arena.device));
    }
  }
  CHECK(revision > 500);
  arena_close(arena);
}

int main(void) {
  edges();
  edits();
  placement();
  differential();
  return pass("Sv48 boundary translation, transaction rollback and page-model comparisons");
}

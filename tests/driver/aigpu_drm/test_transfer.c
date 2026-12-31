// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"

#include <pthread.h>

static unsigned char octet(unsigned int index) {
  unsigned int mixed = 241U * index + index / 197U + index / PAGE * 13U;

  return mixed ^ (mixed >> 8);
}

static void validation(void) {
  struct arena arena = arena_open(4 * PAGE, PAGE);
  __u64 a = allocate(arena, LOCAL, 4 * PAGE);
  __u64 ctx = arena.context;
  struct ag_endpoint *ep = &arena.endpoint;
  struct ag_progress progress;
  struct drm_aigpu_transfer raw;
  struct drm_aigpu_memory before = accounting(arena);
  unsigned char bytes[2 * PAGE];
  struct drm_aigpu_range direct = range(a, 0, 1);
  struct drm_aigpu_memory after;
  __u64 revision = 1;
  __u64 version = 0;
  size_t i;

  memset(bytes, 0x71, sizeof(bytes));
  CHECK(ag_download(ep, ctx, direct, NULL, 1, &progress) == -EINVAL);
  CHECK(ag_upload(ep, ctx, direct, bytes, SIZE_MAX, &progress) == -EINVAL);
  CHECK(ag_upload(ep, ctx, direct, bytes, 1, NULL) == -EINVAL);
  CHECK(ag_upload(ep, ctx, range(a, 3 * PAGE, 0), bytes, sizeof(bytes), &progress) == -ERANGE);
  CHECK(!progress.completed);
  CHECK(ag_download(ep, ctx, range(a, UINT64_MAX, 0), bytes, 3, &progress) == -ERANGE);
  CHECK(ag_copy(ep, ctx, direct, direct, before.max_transfer_bytes + 1, NULL) == -EINVAL);
  CHECK(ag_fill(ep, ctx, direct, bytes, 0, PAGE, NULL) == -EINVAL);
  CHECK(ag_fill(ep, ctx, direct, bytes, 3, 6, NULL) == -EINVAL);
  CHECK(ag_fill(ep, ctx, direct, bytes, 4, 7, NULL) == -EINVAL);
  CHECK(ag_fill(ep, ctx, direct, bytes, 32, PAGE, NULL) == -EINVAL);
  CHECK(ag_fill(ep, ctx, direct, NULL, 16, PAGE, NULL) == -EINVAL);
  CHECK(!apply(arena, &revision, map(PAGE, PAGE, a, PAGE, RW)));
  CHECK(ag_copy(ep, ctx, direct, range(0, PAGE, 1), 4, NULL) == -ESTALE);
  CHECK(ag_copy(ep, ctx, range(0, PAGE, 0), direct, PAGE + 1, &version) == -EFAULT);
  CHECK(ag_copy(ep, ctx, direct, range(0, PAGE, 0), PAGE + 1, &version) == -EFAULT);
  CHECK(!apply(arena, &revision, map(2 * PAGE, PAGE, a, 3 * PAGE, READ)));
  CHECK(ag_upload(ep, ctx, range(0, PAGE, 0), bytes, sizeof(bytes), &progress) == -EACCES);
  CHECK(!progress.completed);
  CHECK(ag_copy(ep, ctx, direct, range(0, PAGE, 0), PAGE + 1, &version) == -EACCES);
  CHECK(ag_fill(ep, ctx, range(0, PAGE, 0), bytes, 16, 2 * PAGE, &version) == -EACCES);
  CHECK(!version);
  CHECK(!lookup(arena, revision, PAGE, READ, 0).marks);

  INIT(raw);
  raw.context = ctx;
  raw.operation = DRM_AIGPU_TRANSFER_DOWNLOAD;
  raw.source = direct;
  raw.bytes = sizeof(raw.data) + 1;
  CHECK(CALL(arena.file, TRANSFER, raw) == -EINVAL);
  raw.operation = DRM_AIGPU_TRANSFER_UPLOAD;
  raw.destination = direct;
  raw.source = range(0, 0, 0);
  CHECK(CALL(arena.file, TRANSFER, raw) == -EINVAL);
  raw.bytes = 1;
  raw.width = 1;
  CHECK(CALL(arena.file, TRANSFER, raw) == -EINVAL);
  raw.width = 0;
  raw.source = direct;
  CHECK(CALL(arena.file, TRANSFER, raw) == -EINVAL);

  after = accounting(arena);
  CHECK(after.read_bytes == before.read_bytes && after.written_bytes == before.written_bytes);
  get(arena, range(a, PAGE, 1), bytes, sizeof(bytes));
  for (i = 0; i < sizeof(bytes); ++i) {
    CHECK(!bytes[i]);
  }
  arena_close(arena);
}

static void overlap(void) {
  struct arena arena = arena_open(4 * PAGE, 2 * PAGE);
  __u64 a = allocate(arena, LOCAL, 4 * PAGE);
  __u64 b = allocate(arena, SYSTEM, 2 * PAGE);
  __u64 address = (1ULL << 30) - PAGE;
  __u64 revision = 1;
  struct drm_aigpu_binding layout[] = {
    map(address, PAGE, a, 3 * PAGE, RW),
    map(address + PAGE, PAGE, a, 0, RW),
    map(address + 2 * PAGE, PAGE, b, PAGE, RW),
    map(address + 3 * PAGE, PAGE, a, 3 * PAGE, RW),
  };
  struct drm_aigpu_memory info;
  unsigned char first[4 * PAGE];
  unsigned char second[2 * PAGE];
  unsigned char reference[4 * PAGE];
  unsigned char output[4 * PAGE];
  const __u64 copied = 3 * sizeof(first) - 41;
  __u64 version;
  size_t i;

  for (i = 0; i < sizeof(first); ++i) {
    first[i] = octet(i);
  }
  memset(second, 111, sizeof(second));
  put(arena, range(a, 0, 1), first, sizeof(first));
  put(arena, range(b, 0, 1), second, sizeof(second));
  CHECK(!ag_vm_apply(&arena.endpoint, arena.context, &revision, layout, 4));
  CHECK(!ag_copy(&arena.endpoint, arena.context, range(a, 7, 17), range(a, 41, 17),
                 sizeof(first) - 41, &version));
  memmove(first + 41, first + 7, sizeof(first) - 41);
  CHECK(version == 18);
  CHECK(ag_copy(&arena.endpoint, arena.context, range(a, 0, 17), range(a, 0, 18), 1, NULL) == -ESTALE);
  get(arena, range(a, 0, version), output, sizeof(output));
  CHECK(!memcmp(first, output, sizeof(output)));

  memcpy(reference, first, sizeof(first));
  CHECK(!ag_copy(&arena.endpoint, arena.context, range(a, 0, version), range(0, address, revision),
                 sizeof(first), &version));
  CHECK(version == revision);
  memcpy(first, reference + PAGE, PAGE);
  memcpy(second + PAGE, reference + 2 * PAGE, PAGE);
  get(arena, range(a, 0, 19), output, sizeof(first));
  CHECK(!memcmp(output, first, sizeof(first)));
  get(arena, range(b, 0, 10), output, sizeof(second));
  CHECK(!memcmp(output, second, sizeof(second)));
  for (i = 0; i < 4; ++i) {
    CHECK(lookup(arena, revision, address + i * PAGE, READ, 0).marks
          == (DRM_AIGPU_MARK_ACCESSED | DRM_AIGPU_MARK_DIRTY));
  }
  CHECK(!apply(arena, &revision, protect(address, 4 * PAGE, READ)));
  CHECK(!lookup(arena, revision, address, READ, 0).marks);
  CHECK(!ag_copy(&arena.endpoint, arena.context, range(0, address, revision), range(a, 0, 19),
                 sizeof(first), &version));
  memcpy(reference, first + 3 * PAGE, PAGE);
  memcpy(reference + PAGE, first, PAGE);
  memcpy(reference + 2 * PAGE, second + PAGE, PAGE);
  memcpy(reference + 3 * PAGE, first + 3 * PAGE, PAGE);
  get(arena, range(a, 0, version), output, sizeof(output));
  CHECK(!memcmp(output, reference, sizeof(output)));
  CHECK(lookup(arena, revision, address + PAGE, READ, 0).marks == DRM_AIGPU_MARK_ACCESSED);
  info = accounting(arena);
  CHECK(info.read_bytes == copied + 3 * sizeof(first) + sizeof(second));
  CHECK(info.written_bytes == copied + sizeof(first) + sizeof(second));
  arena_close(arena);
}

static void patterns(void) {
  struct arena arena = arena_open(2 * PAGE, PAGE);
  __u64 a = allocate(arena, LOCAL, 2 * PAGE);
  __u64 b = allocate(arena, SYSTEM, PAGE);
  __u64 revision = 1;
  __u64 version;
  unsigned char pattern[16];
  unsigned char bytes[3 * PAGE];
  unsigned char reference[3 * PAGE] = {0};
  size_t width;
  size_t i;

  CHECK(!apply(arena, &revision, map(PAGE, PAGE, a, PAGE, RW)));
  CHECK(!apply(arena, &revision, map(2 * PAGE, PAGE, b, 0, RW)));
  CHECK(!apply(arena, &revision, map(3 * PAGE, PAGE, a, 0, RW)));
  for (i = 0; i < sizeof(pattern); ++i) {
    pattern[i] = octet(100 + i);
  }
  for (width = 1; width <= sizeof(pattern); width *= 2) {
    size_t distance;
    for (distance = 1; distance <= width; ++distance) {
      size_t start = PAGE - distance;
      size_t extent = PAGE + width;
      struct drm_aigpu_range target = range(0, PAGE + start, revision);

      CHECK(!ag_fill(&arena.endpoint, arena.context, target, pattern, width, extent, &version));
      CHECK(version == revision);
      for (i = 0; i < extent; ++i) {
        reference[start + i] = pattern[i % width];
      }
      get(arena, range(0, PAGE, revision), bytes, sizeof(bytes));
      CHECK(!memcmp(reference, bytes, sizeof(bytes)));
    }
  }
  arena_close(arena);
}

struct competing_writer {
  struct arena arena;
  __u64 object;
  unsigned int count;
};

static int compete(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct competing_writer *other = opaque;
  struct arena arena = other->arena;
  unsigned char value = 91;

  if (command == DRM_IOCTL_AIGPU_TRANSFER && ++other->count == 2) {
    put(arena, range(other->object, 2 * PAGE - 1, 0), &value, 1);
  }
  return ag_mock_ioctl(arena.file, command, payload, bytes);
}

static void conflicts(void) {
  struct arena arena = arena_open(0, 2 * PAGE);
  __u64 a = allocate(arena, SYSTEM, 2 * PAGE);
  struct competing_writer other = {arena, a, 0};
  struct ag_endpoint endpoint = {&other, compete};
  struct ag_progress progress;
  unsigned char input[PAGE];
  unsigned char output[PAGE];
  size_t i;

  memset(input, 71, sizeof(input));
  CHECK(ag_upload(&endpoint, arena.context, range(a, 0, 1), input, PAGE, &progress) == -ESTALE);
  CHECK(progress.completed == DRM_AIGPU_IO_BYTES && progress.version == 2);
  get(arena, range(a, 0, 3), output, PAGE);
  CHECK(!memcmp(output, input, DRM_AIGPU_IO_BYTES));
  for (i = DRM_AIGPU_IO_BYTES; i < PAGE; ++i) {
    CHECK(output[i] == 0);
  }
  memset(output, 17, sizeof(output));
  other.count = 0;
  CHECK(ag_download(&endpoint, arena.context, range(a, 0, 3), output, PAGE, &progress) == -ESTALE);
  CHECK(progress.completed == DRM_AIGPU_IO_BYTES && progress.version == 3);
  CHECK(!memcmp(output, input, DRM_AIGPU_IO_BYTES));
  for (i = DRM_AIGPU_IO_BYTES; i < PAGE; ++i) {
    CHECK(output[i] == 17);
  }
  arena_close(arena);
}

enum { writers = 4, rounds = 128 };

struct writer {
  struct arena arena;
  pthread_barrier_t *barrier;
  __u64 object;
  __u64 version;
  __u32 pattern;
  int result;
};

static void *do_writes(void *opaque) {
  struct writer *writer = opaque;
  struct arena arena = writer->arena;
  unsigned int round;

  for (round = 0; round < rounds; ++round) {
    struct drm_aigpu_range target = range(writer->object, 0, 1 + round);

    pthread_barrier_wait(writer->barrier);
    writer->result = ag_fill(&arena.endpoint, arena.context, target, &writer->pattern,
                             sizeof(writer->pattern), PAGE, &writer->version);
    pthread_barrier_wait(writer->barrier);
  }
  return NULL;
}

static void concurrent(void) {
  struct arena arena = arena_open(PAGE, 0);
  __u64 object = allocate(arena, LOCAL, PAGE);
  struct writer jobs[writers] = {0};
  pthread_t worker[writers];
  pthread_barrier_t barrier;
  __u32 bytes[PAGE / sizeof(__u32)];
  unsigned int i;
  unsigned int round;

  CHECK(!pthread_barrier_init(&barrier, NULL, writers + 1));
  for (i = 0; i < writers; ++i) {
    jobs[i].arena = arena;
    jobs[i].barrier = &barrier;
    jobs[i].object = object;
    jobs[i].pattern = 0x01050933U * (i + 1);
    CHECK(!pthread_create(&worker[i], NULL, do_writes, &jobs[i]));
  }
  for (round = 0; round < rounds; ++round) {
    __u32 expected = 0;

    pthread_barrier_wait(&barrier);
    pthread_barrier_wait(&barrier);
    for (i = 0; i < writers; ++i) {
      if (!jobs[i].result) {
        CHECK(!expected && jobs[i].version == round + 2);
        expected = jobs[i].pattern;
      } else {
        CHECK(jobs[i].result == -ESTALE);
      }
    }
    CHECK(expected);
    get(arena, range(object, 0, round + 2), bytes, PAGE);
    for (i = 0; i < PAGE / sizeof(*bytes); ++i) {
      CHECK(bytes[i] == expected);
    }
  }
  for (i = 0; i < writers; ++i) {
    CHECK(!pthread_join(worker[i], NULL));
  }
  CHECK(!pthread_barrier_destroy(&barrier));
  CHECK(accounting(arena).written_bytes == rounds * PAGE);
  arena_close(arena);
}

int main(void) {
  validation();
  overlap();
  patterns();
  conflicts();
  concurrent();
  return pass("guarded transfers, scatter aliases, fill phase and concurrent versions");
}

// SPDX-License-Identifier: Apache-2.0
#include "tier_fixture.h"

#include "../../../sw/driver/aigpu_drm/tier/internal.h"
#include <pthread.h>

/* Construct mixtures independently of the backing implementation. */
static unsigned int random_word(unsigned int *seed) {
  *seed ^= *seed << 13;
  *seed ^= *seed >> 17;
  *seed ^= *seed << 5;
  return *seed;
}

static unsigned int populate(unsigned char *page, unsigned int *seed) {
  unsigned int literal = random_word(seed) % 65;
  unsigned int repeat = random_word(seed) % (65 - literal);
  unsigned int i;

  memset(page, 0, PAGE);
  for (i = 0; i < literal; ++i) {
    unsigned int j;
    unsigned char *line = page + i * 64;

    for (j = 0; j < 64; ++j) {
      line[j] = random_word(seed);
    }
    line[7] = line[3] ^ 1;
  }
  for (i = literal; i < literal + repeat; ++i) {
    unsigned int value = random_word(seed) | 1;
    unsigned int j;

    for (j = 0; j < 64; j += 4) {
      memcpy(page + i * 64 + j, &value, 4);
    }
  }
  for (i = 0; i < 64; ++i) {
    unsigned char line[64];
    unsigned int j = random_word(seed) % 64;

    if (j != i) {
      memcpy(line, page + i * 64, 64);
      memcpy(page + i * 64, page + j * 64, 64);
      memcpy(page + j * 64, line, 64);
    }
  }
  return literal * 64 + repeat * 4;
}

static void codec(void) {
  unsigned char input[PAGE + 3], output[PAGE + 3];
  unsigned int seed = 54783241, i;

  for (i = 0; i < 768; ++i) {
    struct ag_saved *saved = NULL;
    unsigned int expected = populate(input + 1, &seed);
    __u64 original;

    CHECK(!ag_snapshot_encode(input + 1, &saved));
    CHECK(saved && ag_snapshot_valid(saved));
    CHECK(saved->bytes == expected && ag_encoding_size(expected));
    memset(output, 231, sizeof(output));
    CHECK(!ag_snapshot_decode(saved, output + 2));
    CHECK(!memcmp(output + 2, input + 1, PAGE));
    CHECK(output[0] == 231 && output[1] == 231 && output[PAGE + 2] == 231);
    original = saved->repeated;
    saved->repeated |= 1;
    saved->literal |= 1;
    CHECK(ag_snapshot_decode(saved, output) == -EUCLEAN);
    saved->repeated = original;
    saved->bytes = PAGE + 1;
    CHECK(ag_snapshot_decode(saved, output) == -EUCLEAN);
    CHECK(!memcmp(output + 2, input + 1, PAGE) && output[1] == 231);
    ag_delete(saved);
  }
  for (i = 0; i <= PAGE + 8; ++i) {
    unsigned int a;
    int possible = 0;

    for (a = 0; a <= 64; ++a) {
      unsigned int b;

      for (b = 0; b <= 64 - a; ++b) {
        if (i == a * 64 + b * 4) {
          possible = 1;
        }
      }
    }
    CHECK(ag_encoding_size(i) == possible);
  }
}

static void persistence(void) {
  enum { count = 133 };
  struct arena arena = arena_open(count * PAGE, count * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, count * PAGE);
  struct drm_aigpu_range all = range(object, 0, 0);
  struct drm_aigpu_page status[count];
  struct ag_tier_progress progress;
  struct ag_progress transfer;
  struct drm_aigpu_cache info;
  struct ag_page_status marks[count];
  unsigned char input[PAGE], output[PAGE];
  unsigned int i, seed = 1903721, sizes[count] = {0};
  __u64 total = 0;

  CHECK(!ag_advise(ep, ctx, all, count * PAGE, advice(3, LOCAL, 0), &progress));
  CHECK(progress.range.completed == count * PAGE && progress.range.version == 1);
  resident(arena, object, 0, 67, LOCAL);
  resident(arena, object, 67, count - 67, SYSTEM);
  for (i = 0; i < count; ++i) {
    sizes[i] = populate(input, &seed);
    total += sizes[i];
    put(arena, range(object, i * PAGE, 0), input, PAGE);
  }
  all.version = 1 + count * (PAGE / DRM_AIGPU_IO_BYTES);
  CHECK(!ag_buffer_seal(ep, ctx, object));
  CHECK(!ag_evict(ep, ctx, all, count * PAGE, &progress));
  CHECK(progress.range.completed == count * PAGE && progress.range.version == all.version);
  CHECK(progress.evicted_bytes == count * PAGE && progress.encoded_bytes == total);
  CHECK(!ag_evict(ep, ctx, all, count * PAGE, &progress));
  CHECK(!progress.evicted_bytes && !progress.encoded_bytes);
  info = cache_info(arena);
  CHECK(!info.resident_system && !info.resident_local && info.saved_bytes == count * PAGE);
  CHECK(info.encoded_bytes == total && info.evicted_bytes == count * PAGE);
  CHECK(info.total_encoded == total && info.stamp == all.version - 1);
  CHECK(!ag_pages(ep, ctx, all, count, 0, marks, &transfer));
  CHECK(!ag_tier_pages(ep, ctx, all, count, status, &progress));
  for (i = 0; i < count; ++i) {
    CHECK(!marks[i].domain && !marks[i].marks);
    CHECK(status[i].stamp == (i + 1) * (PAGE / DRM_AIGPU_IO_BYTES));
    CHECK(status[i].saved && !status[i].domain && !status[i].marks && !status[i].reserved);
    CHECK(status[i].encoded == sizes[i]);
    CHECK(status[i].advice.priority == 3 && status[i].advice.preferred == LOCAL);
  }
  CHECK(ag_discard(ep, ctx, all, PAGE, &transfer) == -EACCES);
  CHECK(!ag_prefetch(ep, ctx, all, count * PAGE, SYSTEM, &transfer));
  CHECK(transfer.version == all.version);
  info = cache_info(arena);
  CHECK(!info.saved_bytes && !info.encoded_bytes && !info.resident_local);
  CHECK(info.restored_bytes == count * PAGE && info.resident_system == count * PAGE);
  CHECK(!accounting(arena).migrated_bytes);
  CHECK(!ag_tier_pages(ep, ctx, all, count, status, &progress));
  seed = 1903721;
  for (i = 0; i < count; ++i) {
    CHECK(status[i].stamp == (i + 1) * (PAGE / DRM_AIGPU_IO_BYTES));
    CHECK(!status[i].saved && status[i].domain == SYSTEM && !status[i].marks && !status[i].encoded);
    CHECK(!memcmp(&status[i].advice, &status[0].advice, sizeof(status[i].advice)));
    CHECK(populate(input, &seed) == sizes[i]);
    get(arena, range(object, i * PAGE, all.version), output, PAGE);
    CHECK(!memcmp(input, output, PAGE));
  }
  CHECK(!ag_evict(ep, ctx, all, count * PAGE, &progress));
  CHECK(!ag_buffer_delete(ep, ctx, object));
  info = cache_info(arena);
  CHECK(!info.saved_bytes && info.discarded_bytes == count * PAGE);
  CHECK(info.evicted_bytes == 2 * count * PAGE && info.total_encoded == 2 * total);
  arena_close(arena);
}

static void faults(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 3 * PAGE);
  struct drm_aigpu_range all = range(object, 0, 0);
  struct drm_aigpu_fault fault, pending;
  struct ag_progress transfer;
  struct ag_tier_progress progress;
  struct drm_aigpu_cache info;
  struct drm_aigpu_page status;
  __u64 revision = 1;
  __u32 value = 0;

  CHECK(!apply(arena, &revision, map(8 * PAGE, PAGE, object, 0, RW)));
  CHECK(!apply(arena, &revision, map(4 * PAGE, PAGE, object, 0, READ)));
  resident(arena, object, 0, 1, SYSTEM);
  resident(arena, object, 1, 1, LOCAL);
  all.version = zero_or_fill(arena, object, 0, 1, 0xdadb1123);
  CHECK(!ag_evict(ep, ctx, all, PAGE, &progress));
  CHECK(progress.evicted_bytes == PAGE && progress.encoded_bytes == 256);
  CHECK(ag_download(ep, ctx, range(0, 4 * PAGE, revision), &value, 4, &transfer) == -EAGAIN);
  CHECK(!value && !transfer.completed);
  CHECK(!ag_pending_fault(ep, ctx, &fault));
  CHECK(fault.object == object && !fault.page_offset && fault.address == 4 * PAGE);
  CHECK(ag_resolve(ep, &fault, LOCAL) == -EDQUOT);
  CHECK(!ag_pending_fault(ep, ctx, &pending));
  CHECK(!memcmp(&fault, &pending, sizeof(fault)));
  CHECK(cache_info(arena).saved_bytes == PAGE);
  CHECK(!ag_resolve(ep, &fault, SYSTEM));
  CHECK(ag_resolve(ep, &fault, SYSTEM) == -ESTALE);
  get(arena, range(0, 8 * PAGE, revision), &value, 4);
  CHECK(value == 0xdadb1123);
  CHECK(!ag_evict(ep, ctx, all, PAGE * 3, &progress));
  CHECK(progress.evicted_bytes == PAGE * 2 && progress.encoded_bytes == 256);
  CHECK(!ag_advise(ep, ctx, all, PAGE, advice(7, SYSTEM, DRM_AIGPU_RETAIN), &progress));
  CHECK(ag_download(ep, ctx, all, &value, 4, &transfer) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &fault));
  CHECK(!ag_discard(ep, ctx, all, 3 * PAGE, &transfer));
  CHECK(transfer.version == all.version + 1);
  CHECK(ag_resolve(ep, &fault, LOCAL) == -ESTALE);
  status = page_info(arena, object, 0);
  CHECK(!status.stamp && !status.saved && !status.domain && status.advice.flags == DRM_AIGPU_RETAIN);
  CHECK(ag_evict(ep, ctx, all, PAGE, &progress) == -ESTALE);
  CHECK(!progress.range.completed);
  all.version = transfer.version;
  CHECK(!ag_discard(ep, ctx, all, 3 * PAGE, &transfer));
  CHECK(transfer.version == all.version);
  resident(arena, object, 0, 1, LOCAL);
  get(arena, all, &value, 4);
  CHECK(!value);
  CHECK(ag_evict(ep, ctx, all, PAGE, &progress) == -EBUSY);
  info = cache_info(arena);
  CHECK(info.stamp == 3 && info.restored_bytes == PAGE && info.discarded_bytes == 2 * PAGE);
  CHECK(info.retained_bytes == PAGE && info.resident_local == PAGE && !info.saved_bytes);
  arena_close(arena);
}

struct race {
  struct arena arena;
  __u64 object;
  int rc;
};

static void *alternate(void *opaque) {
  struct race *race = opaque;
  struct ag_endpoint *ep = &race->arena.endpoint;
  struct drm_aigpu_range source = range(race->object, 0, 2);
  __u64 ctx = race->arena.context;
  unsigned int i;

  for (i = 0; i < 512; ++i) {
    struct ag_tier_progress choice;
    struct ag_progress move;

    race->rc = ag_evict(ep, ctx, source, PAGE, &choice);
    if (race->rc) {
      break;
    }
    race->rc = ag_prefetch(ep, ctx, source, PAGE, (i & 1) ? LOCAL : SYSTEM, &move);
    if (race->rc) {
      break;
    }
  }
  return NULL;
}

static void concurrent(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  __u64 object = allocate(arena, MANAGED, PAGE);
  struct race race = {arena, object, 0};
  pthread_t thread;
  unsigned int i;

  resident(arena, object, 0, 1, SYSTEM);
  CHECK(zero_or_fill(arena, object, 0, 1, 0xaba1db12) == 2);
  CHECK(!pthread_create(&thread, NULL, alternate, &race));
  for (i = 0; i < 512; ++i) {
    struct ag_progress progress;
    __u32 value = 0;
    int rc = ag_download(&arena.endpoint, arena.context, range(object, 0, 2), &value, 4, &progress);

    CHECK((!rc && progress.completed == 4 && value == 0xaba1db12)
          || (rc == -EAGAIN && !progress.completed && !value));
  }
  CHECK(!pthread_join(thread, NULL) && !race.rc);
  CHECK(cache_info(arena).restored_bytes == 512 * PAGE);
  CHECK(!page_info(arena, object, 0).saved);
  arena_close(arena);
}

int main(void) {
  codec();
  persistence();
  faults();
  concurrent();
  return pass("compressed managed backing, restore and concurrent access");
}

// SPDX-License-Identifier: Apache-2.0
#include "tier_fixture.h"
#include "queue_fixture.h"

static int compare(const void *one, const void *two) {
  const struct drm_aigpu_victim *a = one;
  const struct drm_aigpu_victim *b = two;
  __u64 left[] = {a->before.advice.priority, a->before.stamp,
                  a->before.marks & DRM_AIGPU_MARK_DIRTY, a->range.object, a->range.offset};
  __u64 right[] = {b->before.advice.priority, b->before.stamp,
                   b->before.marks & DRM_AIGPU_MARK_DIRTY, b->range.object, b->range.offset};
  size_t i;

  for (i = 0; i < sizeof(left) / sizeof(left[0]); ++i) {
    if (left[i] != right[i]) {
      return left[i] < right[i] ? -1 : 1;
    }
  }
  return 0;
}

static void ordering(void) {
  enum { objects = 7, pages = 31, count = objects * pages };
  struct arena arena = arena_open(count * PAGE, count * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  struct drm_aigpu_victim candidates[count];
  struct drm_aigpu_cache initial;
  struct drm_aigpu_trim trim, executed;
  struct drm_aigpu_pressure policy;
  struct ag_tier_progress change;
  struct ag_progress io;
  struct ag_page_status mark;
  struct drm_aigpu_page status[pages];
  __u64 retained = 0;
  unsigned int i, j;

  memset(candidates, 0, sizeof(candidates));
  for (i = 0; i < objects; ++i) {
    __u64 object = allocate(arena, MANAGED, pages * PAGE);
    __u32 domain = (i & 1) ? SYSTEM : LOCAL;

    resident(arena, object, 0, pages, domain);
    if (i % 3 != 0) {
      zero_or_fill(arena, object, 0, pages, i + 1);
    }
    for (j = 0; j < pages; ++j) {
      unsigned int k = i * pages + j;
      __u32 flags = k % 11 ? 0 : DRM_AIGPU_RETAIN;
      struct drm_aigpu_range here = range(object, j * PAGE, 0);
      struct drm_aigpu_advice spec = advice((k + 3) % 8, domain, flags);

      if (flags) {
        retained += PAGE;
      }
      CHECK(!ag_advise(ep, ctx, here, PAGE, spec, &change));
      if (j & 1) {
        CHECK(!ag_pages(ep, ctx, here, 1, 1, &mark, &io));
      }
      if (j % 5 == 1) {
        __u32 data;

        get(arena, here, &data, sizeof(data));
        CHECK(data == (i % 3 ? i + 1 : 0));
      }
    }
    CHECK(!ag_tier_pages(ep, ctx, range(object, 0, 0), pages, status, &change));
    for (j = 0; j < pages; ++j) {
      struct drm_aigpu_victim *victim = &candidates[i * pages + j];

      victim->range = range(object, j * PAGE, change.range.version);
      victim->before = status[j];
      victim->encoded = i % 3 == 0 ? 0 : PAGE / 16;
    }
  }
  initial = cache_info(arena);
  CHECK(initial.retained_bytes == retained);
  CHECK(!initial.saved_bytes && initial.resident_local + initial.resident_system == count * PAGE);
  qsort(candidates, count, sizeof(candidates[0]), compare);
  for (i = 0; i < 384; ++i) {
    struct drm_aigpu_victim expected[DRM_AIGPU_TRIM_PAGES];
    unsigned int chosen = 0, eligible = 0;
    __u64 encoded = 0;

    policy = pressure(i % DRM_AIGPU_TRIM_PAGES + 1);
    policy.flags = DRM_AIGPU_TRIM_DRY_RUN;
    policy.priority = (i / 3) % 8;
    policy.domain = i % 3;
    policy.oldest_through = (i % 4) ? i % (initial.stamp + 1) : 0;
    if (i % 7 < 3) {
      policy.flags |= DRM_AIGPU_TRIM_CLEAN;
    }
    for (j = 0; j < count; ++j) {
      struct drm_aigpu_page page = candidates[j].before;

      if (page.advice.flags || page.advice.priority > policy.priority) {
        continue;
      }
      if (policy.oldest_through && policy.oldest_through < page.stamp) {
        continue;
      }
      if (policy.domain && policy.domain != page.domain) {
        continue;
      }
      if ((policy.flags & DRM_AIGPU_TRIM_CLEAN) && page.marks == 3) {
        continue;
      }
      ++eligible;
      if (chosen < policy.limit) {
        expected[chosen++] = candidates[j];
        encoded += candidates[j].encoded;
      }
    }
    CHECK(!ag_trim(ep, ctx, policy, &trim));
    CHECK(trim.count == chosen && trim.eligible == eligible && trim.encoded_bytes == encoded);
    CHECK(trim.stamp == initial.stamp && !memcmp(trim.victims, expected, chosen * sizeof(*expected)));
    if (chosen < policy.limit) {
      policy.minimum = chosen + 1;
      policy.flags &= ~DRM_AIGPU_TRIM_DRY_RUN;
      CHECK(ag_trim(ep, ctx, policy, &trim) == -ENOSPC);
    }
  }
  {
    const struct drm_aigpu_cache after = cache_info(arena);

    CHECK(!memcmp(&after, &initial, sizeof(after)));
  }
  policy = pressure(DRM_AIGPU_TRIM_PAGES);
  policy.flags |= DRM_AIGPU_TRIM_DRY_RUN;
  CHECK(!ag_trim(ep, ctx, policy, &trim));
  CHECK(trim.count == DRM_AIGPU_TRIM_PAGES && trim.eligible == count - retained / PAGE);
  policy.flags = 0;
  CHECK(!ag_trim(ep, ctx, policy, &executed));
  trim.pressure.flags = 0;
  CHECK(!memcmp(&trim, &executed, sizeof(trim)));
  for (i = 0; i < trim.count; ++i) {
    struct drm_aigpu_victim *victim = &trim.victims[i];
    struct drm_aigpu_page page = page_info(arena, victim->range.object, victim->range.offset / PAGE);

    CHECK(page.saved && !page.domain && page.stamp == victim->before.stamp);
    CHECK(page.encoded == victim->encoded);
  }
  CHECK(cache_info(arena).encoded_bytes == executed.encoded_bytes);
  do {
    CHECK(!ag_trim(ep, ctx, policy, &executed));
  } while (executed.count);
  initial = cache_info(arena);
  CHECK(initial.retained_bytes == retained && initial.saved_bytes == count * PAGE - retained);
  CHECK(initial.resident_local + initial.resident_system == retained);
  arena_close(arena);
}

static void batches(void) {
  enum { count = 129 };
  struct arena arena = arena_open(PAGE, count * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, count * PAGE);
  struct drm_aigpu_range here = range(object, 126 * PAGE, 1);
  struct ag_tier_progress result;
  struct drm_aigpu_cache info;

  resident(arena, object, 0, count, SYSTEM);
  CHECK(!ag_advise(ep, ctx, here, PAGE, advice(0, 0, DRM_AIGPU_RETAIN), &result));
  CHECK(ag_evict(ep, ctx, range(object, 0, 1), count * PAGE, &result) == -EBUSY);
  CHECK(result.range.completed == 64 * PAGE && result.range.version == 1);
  CHECK(result.evicted_bytes == 64 * PAGE && !result.encoded_bytes);
  info = cache_info(arena);
  CHECK(info.saved_bytes == 64 * PAGE && info.retained_bytes == PAGE);
  CHECK(page_info(arena, object, 63).saved && page_info(arena, object, 64).domain);
  CHECK(!ag_advise(ep, ctx, here, PAGE, advice(5, SYSTEM, 0), &result));
  CHECK(!ag_evict(ep, ctx, range(object, 0, 1), count * PAGE, &result));
  CHECK(result.range.completed == count * PAGE && result.evicted_bytes == 65 * PAGE);
  CHECK(cache_info(arena).saved_bytes == count * PAGE);
  arena_close(arena);
}

static void encoded_budget(void) {
  enum { bytes = 16U << 20, limit = 8U << 20 };
  struct arena arena = arena_open(bytes, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, bytes);
  struct drm_aigpu_range all = range(object, 0, 0);
  struct ag_tier_progress result;
  struct drm_aigpu_trim trim;
  struct drm_aigpu_cache after;
  struct drm_aigpu_pressure policy = pressure(1);
  unsigned int pattern[4] = {1, 2, 3, 4}, copy[4];

  CHECK(cache_info(arena).encoded_limit == limit);
  resident(arena, object, 0, bytes / PAGE, LOCAL);
  CHECK(!ag_fill(ep, ctx, all, pattern, sizeof(pattern), bytes, NULL));
  CHECK(ag_evict(ep, ctx, all, bytes, &result) == -ENOSPC);
  CHECK(result.range.completed == limit && result.evicted_bytes == limit);
  CHECK(result.encoded_bytes == limit);
  CHECK(ag_trim(ep, ctx, policy, &trim) == -ENOSPC);
  policy.flags = DRM_AIGPU_TRIM_DRY_RUN;
  CHECK(ag_trim(ep, ctx, policy, &trim) == -ENOSPC);
  CHECK(cache_info(arena).resident_local == bytes - limit);
  resident(arena, object, 0, 1, SYSTEM);
  CHECK(ag_evict(ep, ctx, range(object, limit, 0), 2 * PAGE, &result) == -ENOSPC);
  CHECK(!result.range.completed && !result.encoded_bytes && !result.evicted_bytes);
  CHECK(page_info(arena, object, limit / PAGE).domain == LOCAL);
  CHECK(cache_info(arena).encoded_bytes == limit - PAGE);
  CHECK(!ag_evict(ep, ctx, range(object, limit, 0), PAGE, &result));
  CHECK(result.encoded_bytes == PAGE);
  zero_or_fill(arena, object, bytes / PAGE - 1, 1, 0);
  CHECK(!ag_evict(ep, ctx, range(object, bytes - PAGE, 0), PAGE, &result));
  CHECK(result.evicted_bytes == PAGE && !result.encoded_bytes);
  after = cache_info(arena);
  CHECK(after.saved_bytes == limit + PAGE && after.encoded_bytes == limit);
  resident(arena, object, 0, bytes / PAGE, LOCAL);
  get(arena, range(object, limit - sizeof(copy), 0), copy, sizeof(copy));
  CHECK(!memcmp(copy, pattern, sizeof(copy)));
  get(arena, range(object, bytes - sizeof(copy), 0), copy, sizeof(copy));
  CHECK(!copy[0] && !copy[1] && !copy[2] && !copy[3]);
  CHECK(!cache_info(arena).encoded_bytes);
  arena_close(arena);
}

static void logical_budget(void) {
  enum { bytes = 16U << 20 };
  struct arena arena = arena_open(bytes, PAGE);
  struct arena other = arena;
  struct drm_aigpu_context second = create(1, 0, 2);
  struct ag_tier_progress result;
  __u64 spare, theirs;
  unsigned int i;

  second.reservation.local_bytes = bytes;
  other.file = client(arena.device, 101, 0);
  other.endpoint = bind_client(other.file);
  CHECK(!CALL(other.file, CONTEXT, second));
  other.context = second.handle;
  CHECK(cache_info(arena).saved_limit == 2 * bytes);
  for (i = 0; i < 4; ++i) {
    struct arena a = (i & 1) ? arena : other;
    __u64 object = allocate(a, MANAGED, bytes);

    resident(a, object, 0, bytes / PAGE, LOCAL);
    CHECK(!ag_evict(&a.endpoint, a.context, range(object, 0, 1), bytes, &result));
    CHECK(!result.encoded_bytes && result.evicted_bytes == bytes);
  }
  spare = allocate(arena, MANAGED, PAGE);
  resident(arena, spare, 0, 1, SYSTEM);
  CHECK(ag_evict(&arena.endpoint, arena.context, range(spare, 0, 0), PAGE, &result) == -ENOSPC);
  CHECK(!result.range.completed);
  theirs = allocate(other, MANAGED, PAGE);
  CHECK(ag_evict(&arena.endpoint, arena.context, range(theirs, 0, 0), PAGE, &result) == -ENOENT);
  CHECK(ag_evict(&other.endpoint, arena.context, range(spare, 0, 0), PAGE, &result) == -ENOENT);
  {
    struct drm_aigpu_context third = create(1, 0, 4);
    struct arena a = arena;
    __u64 extra;

    CHECK(!CALL(arena.file, CONTEXT, third));
    a.context = third.handle;
    extra = allocate(a, MANAGED, PAGE);
    resident(a, extra, 0, 1, SYSTEM);
    CHECK(ag_evict(&a.endpoint, a.context, range(extra, 0, 0), PAGE, &result) == -ENOSPC);
    CHECK(!cache_info(a).saved_bytes);
    CHECK(!ag_mock_close(other.file));
    CHECK(!ag_evict(&a.endpoint, a.context, range(extra, 0, 0), PAGE, &result));
    CHECK(cache_info(a).saved_bytes == PAGE);
    CHECK(!ag_release(&a.endpoint, a.context));
  }
  CHECK(ag_evict(&arena.endpoint, arena.context, range(spare, 0, 0), PAGE, &result) == -ENOSPC);
  arena_close(arena);
}

static void queue_restore(void) {
  struct arena arena = arena_open(2 * PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = map_all(arena, MANAGED, 2 * PAGE);
  __u64 queue = new_queue(arena, 0, 8);
  __u64 word = 0xa24001566fbc709fULL;
  struct ag_batch batch = {0};
  struct ag_ticket ticket;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_trim trim;
  struct drm_aigpu_step trace;
  struct drm_aigpu_page pages[2];
  struct ag_tier_progress progress;

  resident(arena, object, 0, 2, LOCAL);
  write_value(arena, BASE, word);
  CHECK(!ag_batch_move(&batch, BASE + PAGE, BASE, PAGE));
  ticket = post(arena, queue, &batch, 2, 0, 1);
  CHECK(!ag_trim(ep, ctx, pressure(2), &trim));
  CHECK(trim.count == 2 && trim.victims[0].range.offset == PAGE && trim.encoded_bytes == 64);
  CHECK(step(arena, 1).faulted == 1);
  CHECK(!ag_pending_fault(ep, ctx, &fault) && fault.access == READ);
  CHECK(!ag_resolve(ep, &fault, SYSTEM));
  CHECK(step(arena, 1).faulted == 1);
  CHECK(!ag_pending_fault(ep, ctx, &fault) && fault.access == WRITE);
  CHECK(!ag_resolve(ep, &fault, SYSTEM));
  CHECK(cache_info(arena).stamp == 1);
  CHECK(!ag_drive(ep, &ticket, 1, &trace));
  CHECK(trace.read_bytes == PAGE && trace.written_bytes == PAGE);
  CHECK(!ag_tier_pages(ep, ctx, range(object, 0, 0), 2, pages, &progress));
  CHECK(pages[0].stamp == 2 && pages[1].stamp == 2);
  CHECK(pages[0].marks == 1 && pages[1].marks == 3);
  CHECK(read_value(arena, BASE + PAGE) == word);
  CHECK(!ag_trim(ep, ctx, pressure(2), &trim));
  reset(arena);
  CHECK(ag_trim(ep, ctx, pressure(2), &trim) == -EIO);
  arena_close(arena);
}

int main(void) {
  ordering();
  batches();
  encoded_budget();
  logical_budget();
  queue_restore();
  return pass("tier pressure, budgets, retained pages and queue replay");
}

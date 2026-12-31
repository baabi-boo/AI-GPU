// SPDX-License-Identifier: Apache-2.0
#include "service_fixture.h"

static void overlap(void) {
  struct arena arena = arena_open(2 * PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 7 * PAGE);
  struct drm_aigpu_service_policy choose = policy(EVICT | FALLBACK);
  struct drm_aigpu_service trial, commit;
  struct drm_aigpu_cache before, after;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_range from, to;
  __u64 version, actual;
  __u8 expected[4 * PAGE] = {0};
  __u8 observed[sizeof(expected)];
  const __u32 start = PAGE - 5;
  const __u32 end = 2 * PAGE - 6;
  const __u32 bytes = PAGE + 12;
  unsigned i;

  for (i = 0; i < 3; ++i) {
    resident(arena, object, i, 1, SYSTEM);
    zero_or_fill(arena, object, i, 1, (i + 1) * 0x11111111U);
    memset(expected + i * PAGE, (i + 1) * 17, PAGE);
    if (i != 1) {
      evict(arena, object, i, 1);
      set_advice(arena, object, i, advice(4, LOCAL, 0));
    }
  }
  resident(arena, object, 4, 1, SYSTEM);
  resident(arena, object, 5, 2, LOCAL);
  set_advice(arena, object, 4, advice(5, 0, 0));
  set_advice(arena, object, 6, advice(0, 0, DRM_AIGPU_RETAIN));
  version = zero_or_fill(arena, object, 4, 3, 7);
  from = range(object, start, version);
  to = range(object, end, version);
  CHECK(ag_copy(ep, ctx, from, to, bytes, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(fault.object == object && fault.access == READ && !fault.page_offset);
  CHECK(ag_service(ep, &fault, choose, &commit) == -EDQUOT);
  set_advice(arena, object, 6, advice(1, 0, 0));
  before = cache_info(arena);
  CHECK(ag_service(ep, &fault, policy(EVICT | CLEAN | FALLBACK), &commit) == -EDQUOT);
  choose.oldest_through = before.stamp - 1;
  CHECK(ag_service(ep, &fault, choose, &commit) == -EDQUOT);
  choose.oldest_through = before.stamp;
  choose.priority = 4;
  CHECK(ag_service(ep, &fault, choose, &commit) == -EDQUOT);
  CHECK(ag_service(ep, &fault, policy(FALLBACK), &commit) == -EDQUOT);
  choose = policy(PREVIEW | EVICT);
  choose.domain = SYSTEM;
  CHECK(ag_service(ep, &fault, choose, &commit) == -EDQUOT);
  choose.domain = 0;
  CHECK(!ag_service(ep, &fault, choose, &trial));
  CHECK(trial.requests == 4 && trial.displaced == 3 && !trial.deviations);
  CHECK(trial.transfer_bytes == bytes && trial.operation == DRM_AIGPU_TRANSFER_COPY);
  CHECK(trial.assigned_system == 1 && trial.assigned_local == 2);
  CHECK(!trial.free.local_bytes && !trial.free.system_bytes);
  CHECK(trial.free.eligible_local == 2 && trial.free.eligible_system == 1);
  CHECK(trial.restored_bytes == 2 * PAGE && trial.reclaimed_bytes == 512);
  CHECK(trial.evicted_bytes == 3 * PAGE && trial.encoded_bytes == 768);
  CHECK(trial.victims[0].range.offset == 5 * PAGE);
  CHECK(trial.victims[1].range.offset == 6 * PAGE);
  CHECK(trial.victims[2].range.offset == 4 * PAGE);
  for (i = 0; i < 4; ++i) {
    const struct drm_aigpu_demand *demand = &trial.demand[i];

    CHECK(demand->range.object == object && demand->range.offset == i * PAGE);
    CHECK(demand->range.version == version && demand->target == (i % 2 ? SYSTEM : LOCAL));
    CHECK(demand->access == (i == 0 ? READ : i == 3 ? WRITE : RW));
  }
  after = cache_info(arena);
  CHECK(!memcmp(&before, &after, sizeof(before)));
  CHECK(pending(arena).ticket == fault.ticket);
  choose.flags &= ~PREVIEW;
  trial.policy.flags = choose.flags;
  CHECK(!ag_service(ep, &fault, choose, &commit));
  CHECK(!memcmp(&trial, &commit, sizeof(commit)));
  no_fault(arena);
  CHECK(ag_service(ep, &fault, choose, &commit) == -ESTALE);
  after = cache_info(arena);
  CHECK(after.stamp == before.stamp && after.saved_bytes == 3 * PAGE);
  CHECK(after.encoded_bytes == 768 && after.restored_bytes == 2 * PAGE);
  CHECK(page_info(arena, object, 6).saved && !page_info(arena, object, 2).marks);
  CHECK(!ag_copy(ep, ctx, from, to, bytes, &actual) && actual == version + 1);
  memmove(expected + end, expected + start, bytes);
  get(arena, range(object, 0, actual), observed, sizeof(observed));
  CHECK(!memcmp(expected, observed, sizeof(expected)));
  arena_close(arena);
}

static void mapping_guards(void) {
  struct arena arena = arena_open(PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = map_all(arena, MANAGED, 3 * PAGE);
  struct drm_aigpu_service_policy choose = policy(EVICT | FALLBACK);
  struct drm_aigpu_service commit;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_range src = range(object, 0, 1);
  struct drm_aigpu_range dst = range(0, BASE + PAGE, 0);
  __u64 revision = 2;
  __u32 pattern = 17;

  CHECK(ag_copy(ep, ctx, src, dst, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(!fault.revision);
  CHECK(!apply(arena, &revision, protect(BASE + PAGE, PAGE, READ)));
  CHECK(ag_service(ep, &fault, choose, &commit) == -ESTALE);
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(ag_copy(ep, ctx, src, dst, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_service(ep, &fault, choose, &commit) == -EACCES);
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(ag_copy(ep, ctx, src, range(object, 3 * PAGE, 0), 1, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_service(ep, &fault, choose, &commit) == -ERANGE);
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(!cache_info(arena).resident_system);
  CHECK(!apply(arena, &revision, protect(BASE + PAGE, PAGE, RW)));
  CHECK(ag_copy(ep, ctx, src, dst, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  resident(arena, object, 2, 1, SYSTEM);
  CHECK(zero_or_fill(arena, object, 2, 1, pattern) == 2);
  CHECK(ag_service(ep, &fault, choose, &commit) == -ESTALE);
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(ag_copy(ep, ctx, range(0, BASE, 0), dst, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(fault.address == BASE && fault.revision == revision);
  CHECK(!apply(arena, &revision, unmap(BASE + PAGE, PAGE)));
  no_fault(arena);
  CHECK(ag_service(ep, &fault, choose, &commit) == -ESTALE);
  CHECK(!apply(arena, &revision, map(BASE + PAGE, PAGE, object, 0, RW)));
  CHECK(ag_copy(ep, ctx, range(0, BASE, 0), dst, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_fill(ep, ctx, range(object, 0, 0), &pattern, 4, 2 * PAGE, NULL) == -EAGAIN);
  CHECK(pending(arena).repeats == 1);
  CHECK(!ag_service(ep, &fault, choose, &commit));
  CHECK(commit.revision == revision && commit.requests == 1);
  CHECK(commit.operation == DRM_AIGPU_TRANSFER_COPY && commit.demand[0].access == RW);
  CHECK(commit.transfer_bytes == PAGE && !commit.displaced);
  CHECK(!ag_copy(ep, ctx, range(0, BASE, 0), dst, PAGE, NULL));
  CHECK(!page_info(arena, object, 1).domain);
  arena_close(arena);
}

static void working_set(void) {
  struct arena arena = arena_open(PAGE, 32 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 35 * PAGE);
  struct drm_aigpu_service commit;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service_policy place = policy(EVICT);
  struct drm_aigpu_range dst = range(object, 0, 0);
  __u8 pattern = 41;

  CHECK(ag_fill(ep, ctx, dst, &pattern, 1, 32 * PAGE + 1, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_service(ep, &fault, place, &commit) == -E2BIG);
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(!cache_info(arena).resident_system);
  CHECK(ag_fill(ep, ctx, dst, &pattern, 1, 32 * PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(!ag_service(ep, &fault, place, &commit));
  CHECK(commit.requests == 32 && commit.assigned_system == 32 && !commit.displaced);
  CHECK(!ag_fill(ep, ctx, dst, &pattern, 1, 32 * PAGE, NULL));
  CHECK(ag_copy(ep, ctx, dst, range(object, 32 * PAGE, 0), PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(fault.access == WRITE && fault.page_offset == 32 * PAGE);
  place.flags |= FALLBACK;
  CHECK(!ag_service(ep, &fault, place, &commit));
  CHECK(!commit.displaced && commit.assigned_local == 1 && commit.deviations == 1);
  CHECK(commit.free.eligible_system == 31);
  CHECK(!ag_copy(ep, ctx, dst, range(object, 32 * PAGE, 0), PAGE, NULL));
  CHECK(ag_copy(ep, ctx, dst, range(object, 33 * PAGE, 0), PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(!ag_service(ep, &fault, place, &commit));
  CHECK(commit.displaced == 1 && commit.assigned_system == 1);
  CHECK(commit.victims[0].range.offset == PAGE);
  CHECK(!ag_copy(ep, ctx, dst, range(object, 33 * PAGE, 0), PAGE, NULL));
  CHECK(ag_fill(ep, ctx, dst, &pattern, 1, 4 * PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  reset(arena);
  CHECK(ag_service(ep, &fault, place, &commit) == -EIO);
  arena_close(arena);
}

// Under a full saved payload or page quota a restore must still be able
// to trade places with a resident page. A new hole has no such credit.
static void full_backing(int literal) {
  const __u32 batch = 2048;
  struct arena arena = arena_open(PAGE, batch * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 primary = allocate(arena, MANAGED, batch * PAGE);
  __u64 displaced = allocate(arena, MANAGED, batch * PAGE);
  __u64 hole = allocate(arena, MANAGED, PAGE);
  struct drm_aigpu_cache before, after;
  struct drm_aigpu_service commit;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service_policy choose = policy(EVICT);
  struct ag_progress progress;
  __u8 first[16] = {0}, second[16] = {0}, output[16];
  unsigned i;

  if (literal) {
    first[1] = 11;
    second[1] = 23;
  }
  resident(arena, primary, 0, batch, SYSTEM);
  CHECK(!ag_fill(ep, ctx, range(primary, 0, 1), first, 16, batch * PAGE, NULL));
  evict(arena, primary, 0, batch);
  if (!literal) {
    for (i = 0; i < 3; ++i) {
      __u64 other = allocate(arena, MANAGED, batch * PAGE);

      resident(arena, other, 0, batch, SYSTEM);
      evict(arena, other, 0, batch);
    }
  }
  resident(arena, displaced, 0, batch, SYSTEM);
  CHECK(!ag_fill(ep, ctx, range(displaced, 0, 1), second, 16, batch * PAGE, NULL));
  before = cache_info(arena);
  if (literal) {
    CHECK(before.encoded_bytes == before.encoded_limit);
  } else {
    CHECK(before.saved_bytes == before.saved_limit && !before.encoded_bytes);
  }
  CHECK(ag_download(ep, ctx, range(hole, 0, 1), output, 16, &progress) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_service(ep, &fault, choose, &commit) == -ENOSPC);
  CHECK(pending(arena).ticket == fault.ticket);
  after = cache_info(arena);
  CHECK(!memcmp(&before, &after, sizeof(after)));
  CHECK(!ag_cancel_fault(ep, &fault));
  CHECK(ag_download(ep, ctx, range(primary, 0, 2), output, 16, &progress) == -EAGAIN);
  fault = pending(arena);
  CHECK(!ag_service(ep, &fault, choose, &commit));
  CHECK(commit.displaced == 1 && commit.restored_bytes == PAGE);
  CHECK(commit.victims[0].range.object == displaced && !commit.victims[0].range.offset);
  CHECK(commit.encoded_bytes == commit.reclaimed_bytes);
  CHECK(commit.reclaimed_bytes == (literal ? PAGE : 0));
  after = cache_info(arena);
  CHECK(before.saved_bytes == after.saved_bytes && before.encoded_bytes == after.encoded_bytes);
  get(arena, range(primary, 0, 2), output, 16);
  CHECK(!memcmp(output, first, 16));
  CHECK(ag_download(ep, ctx, range(displaced, 0, 2), output, 16, &progress) == -EAGAIN);
  fault = pending(arena);
  CHECK(!ag_service(ep, &fault, choose, &commit));
  get(arena, range(displaced, 0, 2), output, 16);
  CHECK(!memcmp(output, second, 16));
  arena_close(arena);
}

// Simultaneous per-domain and context-wide pressure. Only one eviction
// must be SYSTEM. The two cheapest remaining pages are both LOCAL.
static void shared_pressure(void) {
  const __u32 size = 16 * 1024 * 1024;
  struct arena arena = arena_open(size + 4 * PAGE, size);
  __u64 object = allocate(arena, MANAGED, 7 * PAGE);
  struct drm_aigpu_service commit;
  struct drm_aigpu_fault fault;
  __u32 pattern = 0xaabbccdd;
  struct drm_aigpu_range target = range(object, 4 * PAGE, 1);

  allocate(arena, LOCAL, size);
  allocate(arena, SYSTEM, size - 4 * PAGE);
  resident(arena, object, 0, 2, SYSTEM);
  resident(arena, object, 2, 2, LOCAL);
  set_advice(arena, object, 0, advice(6, 0, 0));
  set_advice(arena, object, 1, advice(5, 0, 0));
  CHECK(ag_fill(&arena.endpoint, arena.context, target, &pattern, 4, 3 * PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(ag_service(&arena.endpoint, &fault, policy(FALLBACK), &commit) == -ENOSPC);
  CHECK(!ag_service(&arena.endpoint, &fault, policy(EVICT), &commit));
  CHECK(!commit.free.total_bytes && commit.free.system_bytes == 2 * PAGE);
  CHECK(commit.displaced == 3 && commit.assigned_system == 3 && !commit.deviations);
  CHECK(commit.victims[0].range.offset == 2 * PAGE);
  CHECK(commit.victims[1].range.offset == 3 * PAGE);
  CHECK(commit.victims[2].range.offset == PAGE);
  CHECK(!ag_fill(&arena.endpoint, arena.context, target, &pattern, 4, 3 * PAGE, NULL));
  CHECK(page_info(arena, object, 0).domain == SYSTEM);
  arena_close(arena);
}

int main(void) {
  overlap();
  mapping_guards();
  working_set();
  full_backing(1);
  full_backing(0);
  shared_pressure();
  return pass("transactional managed service and quota swaps");
}

// SPDX-License-Identifier: Apache-2.0
#include "tier_fixture.h"

static void direct(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 2 * PAGE);
  struct drm_aigpu_range all = range(object, 0, 1);
  struct drm_aigpu_tier tier;
  struct drm_aigpu_cache cache;
  struct drm_aigpu_trim trim;
  struct drm_aigpu_query query;
  struct ag_tier_progress progress;
  struct drm_aigpu_page page;

  INIT(query);
  CHECK(!CALL(arena.file, QUERY, query));
  CHECK(query.capabilities & DRM_AIGPU_CAP_TIER);
  INIT(cache);
  cache.context = ctx;
  cache.reserved = 1;
  CHECK(CALL(arena.file, CACHE, cache) == -EINVAL);
  cache.reserved = 0;
  cache.resident_local = cache.retained_bytes = UINT64_MAX;
  CHECK(!CALL(arena.file, CACHE, cache));
  CHECK(!cache.resident_local && !cache.retained_bytes);
  INIT(tier);
  tier.context = ctx;
  tier.range = all;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.count = 65;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.count = 3;
  CHECK(CALL(arena.file, TIER, tier) == -ERANGE);
  tier.count = 1;
  tier.range.offset = UINT64_MAX - PAGE + 1;
  CHECK(CALL(arena.file, TIER, tier) == -ERANGE);
  tier.range.offset = 1;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.range.offset = 0;
  tier.range.version = 2;
  CHECK(CALL(arena.file, TIER, tier) == -ESTALE);
  tier.range.version = 0;
  tier.operation = 3;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.operation = DRM_AIGPU_TIER_ADVISE;
  tier.advice = advice(8, LOCAL, 0);
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.advice = advice(7, MANAGED, 0);
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.advice = advice(0, 0, 2);
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.advice = advice(7, SYSTEM, DRM_AIGPU_RETAIN);
  tier.advice.reserved = 1;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.advice.reserved = 0;
  CHECK(!CALL(arena.file, TIER, tier));
  CHECK(tier.pages[0].advice.priority == 7 && tier.range.version == 1);
  tier.operation = DRM_AIGPU_TIER_GET;
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  tier.advice = advice(0, 0, 0);
  tier.range.object = allocate(arena, SYSTEM, PAGE);
  CHECK(CALL(arena.file, TIER, tier) == -EINVAL);
  CHECK(ag_evict(ep, ctx, tier.range, PAGE, &progress) == -EINVAL);
  CHECK(ag_evict(ep, ctx, all, PAGE * 3, &progress) == -ERANGE);
  CHECK(ag_evict(ep, ctx, all, PAGE + 1, &progress) == -EINVAL);
  CHECK(ag_evict(ep, ctx, all, PAGE, NULL) == -EINVAL);
  CHECK(ag_tier_pages(ep, ctx, all, SIZE_MAX, &page, &progress) == -EINVAL);
  CHECK(ag_tier_pages(ep, ctx, all, 0, &page, &progress) == -EINVAL);
  CHECK(ag_tier_pages(ep, ctx, all, 1, NULL, &progress) == -EINVAL);
  CHECK(ag_advise(ep, ctx, all, PAGE, advice(0, 0, 4), &progress) == -EINVAL);
  CHECK(!progress.range.completed && !progress.range.version);
  CHECK(ag_cache_info(NULL, ctx, &cache) == -EINVAL);
  CHECK(ag_cache_info(ep, ctx, NULL) == -EINVAL);
  CHECK(ag_trim(ep, ctx, pressure(0), &trim) == -EINVAL);
  CHECK(ag_trim(ep, ctx, pressure(DRM_AIGPU_TRIM_PAGES + 1), &trim) == -EINVAL);
  CHECK(ag_trim(ep, ctx, pressure(1), NULL) == -EINVAL);
  INIT(trim);
  trim.context = ctx;
  trim.pressure = pressure(2);
  trim.pressure.domain = MANAGED;
  CHECK(CALL(arena.file, TRIM, trim) == -EINVAL);
  trim.pressure.domain = 0;
  trim.pressure.minimum = 3;
  CHECK(CALL(arena.file, TRIM, trim) == -EINVAL);
  trim.pressure.minimum = 0;
  trim.pressure.flags = 4;
  CHECK(CALL(arena.file, TRIM, trim) == -EINVAL);
  trim.pressure.flags = 0;
  trim.pressure.priority = 8;
  CHECK(CALL(arena.file, TRIM, trim) == -EINVAL);
  trim.pressure.priority = 7;
  trim.pressure.reserved = 1;
  CHECK(CALL(arena.file, TRIM, trim) == -EINVAL);
  arena_close(arena);
}

struct proxy {
  struct arena arena;
  __u64 object;
  unsigned int damage;
  unsigned int tier_calls;
};

static void damage_cache(struct drm_aigpu_cache *reply, unsigned int which) {
  switch (which) {
  case 0:
    reply->resident_local = UINT64_MAX - PAGE + 1;
    reply->resident_system = PAGE;
    break;
  case 1:
    reply->restored_bytes = PAGE;
    break;
  case 2:
    reply->encoded_bytes = 4;
    break;
  case 3:
    reply->saved_bytes = reply->saved_limit + PAGE;
    break;
  case 4:
    reply->total_encoded = 1;
    break;
  case 5:
    reply->retained_bytes = 9 * PAGE;
    break;
  case 6:
    ++reply->context;
    break;
  case 7:
    reply->reserved = 1;
    break;
  case 8:
    reply->saved_bytes = reply->evicted_bytes = PAGE;
    reply->encoded_bytes = reply->total_encoded = PAGE - 4;
    break;
  case 9:
    reply->evicted_bytes = reply->restored_bytes = PAGE;
    reply->total_encoded = PAGE - 4;
    break;
  case 10:
    reply->evicted_bytes = 2 * PAGE;
    reply->saved_bytes = reply->restored_bytes = PAGE;
    reply->total_encoded = 2 * PAGE;
    reply->encoded_bytes = PAGE - 64;
    break;
  default:
    CHECK(0);
  }
}

static void damage_trim(struct drm_aigpu_trim *reply, unsigned int which) {
  struct drm_aigpu_victim *a = &reply->victims[0];
  struct drm_aigpu_victim *b = &reply->victims[1];

  switch (which) {
  case 0:
    reply->eligible = 1;
    break;
  case 1:
    ++reply->count;
    break;
  case 2:
    b->before.advice.flags = DRM_AIGPU_RETAIN;
    break;
  case 3:
    b->range.offset = a->range.offset;
    b->before.advice.priority = 1;
    break;
  case 4:
    ++b->range.version;
    break;
  case 5:
    a->range.offset = 7 * PAGE;
    break;
  case 6:
    b->encoded = PAGE - 4;
    reply->encoded_bytes = a->encoded + b->encoded;
    break;
  case 7:
    a->before.stamp = reply->stamp + 1;
    break;
  case 8:
    a->before.marks = DRM_AIGPU_MARK_DIRTY;
    break;
  case 9:
    ++reply->encoded_bytes;
    break;
  case 10:
    reply->victims[2].range.offset = PAGE;
    break;
  case 11:
    reply->pressure.limit = 9;
    break;
  case 12:
    reply->count = 0;
    break;
  default:
    CHECK(0);
  }
}

static void damage_tier(struct drm_aigpu_tier *reply, unsigned int which) {
  struct drm_aigpu_page *page = &reply->pages[0];

  switch (which) {
  case 0:
    page->marks = DRM_AIGPU_MARK_DIRTY;
    break;
  case 1:
    reply->operation = DRM_AIGPU_TIER_EVICT;
    break;
  case 2:
    page->encoded = 4;
    break;
  case 3:
    page->saved = 1;
    break;
  case 4:
    page->advice.priority = 8;
    break;
  case 5:
    ++reply->range.version;
    break;
  case 6:
    page->domain = 0;
    page->marks = 0;
    break;
  case 7:
    ++reply->count;
    break;
  case 8:
    reply->evicted = 1ULL << 63;
    break;
  case 9:
    reply->pages[2].advice.preferred = 1;
    break;
  case 10:
    page->reserved = 1;
    break;
  case 11:
    ++page->stamp;
    break;
  case 12:
    ++reply->context;
    break;
  case 13:
    reply->evicted = 1;
    break;
  case 14:
    reply->evicted_bytes = PAGE;
    break;
  case 15:
    page->advice.priority = 5;
    break;
  case 16:
    reply->evicted = 0;
    break;
  default:
    CHECK(0);
  }
}

static int intercept(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct proxy *proxy = opaque;
  int rc = ag_mock_ioctl(proxy->arena.file, command, payload, bytes);

  if (rc) {
    return rc;
  }
  if (command == DRM_IOCTL_AIGPU_CACHE) {
    damage_cache(payload, proxy->damage);
  } else if (command == DRM_IOCTL_AIGPU_TRIM) {
    damage_trim(payload, proxy->damage);
  } else if (command == DRM_IOCTL_AIGPU_TIER) {
    struct drm_aigpu_tier *reply = payload;

    if (proxy->damage == 17 && !proxy->tier_calls++) {
      zero_or_fill(proxy->arena, proxy->object, 65, 1, 3);
    } else if (reply->count != DRM_AIGPU_TIER_PAGES) {
      damage_tier(reply, proxy->damage);
    }
  }
  return 0;
}

static void responses(void) {
  struct arena arena = arena_open(PAGE, 66 * PAGE);
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 66 * PAGE);
  struct proxy proxy = {arena, object, 0, 0};
  struct ag_endpoint ep = { .opaque = &proxy, .request = intercept };
  struct drm_aigpu_range all = range(object, 0, 0);
  struct drm_aigpu_range last = range(object, 64 * PAGE, 0);
  struct drm_aigpu_pressure policy = pressure(2);
  struct drm_aigpu_page pages[66];
  struct ag_tier_progress progress;
  struct drm_aigpu_cache cache = {0};
  struct drm_aigpu_trim trim = {0};
  struct ag_progress io;

  resident(arena, object, 0, 8, SYSTEM);
  zero_or_fill(arena, object, 0, 8, 9);
  for (proxy.damage = 0; proxy.damage < 11; ++proxy.damage) {
    CHECK(ag_cache_info(&ep, ctx, &cache) == -EPROTO && !cache.context);
  }
  policy.flags = DRM_AIGPU_TRIM_DRY_RUN;
  for (proxy.damage = 0; proxy.damage < 13; ++proxy.damage) {
    CHECK(ag_trim(&ep, ctx, policy, &trim) == -EPROTO && !trim.context);
  }
  resident(arena, object, 8, 58, SYSTEM);
  CHECK(!ag_prefetch(&arena.endpoint, ctx, all, PAGE, LOCAL, &io));
  zero_or_fill(arena, object, 64, 2, 2);
  for (proxy.damage = 0; proxy.damage < 15; ++proxy.damage) {
    memset(pages, 0xa1, sizeof(pages));
    CHECK(ag_tier_pages(&ep, ctx, all, 66, pages, &progress) == -EPROTO);
    CHECK(progress.range.completed == 64 * PAGE && progress.range.version == 3);
    CHECK(pages[0].domain == LOCAL && pages[63].domain == SYSTEM);
    CHECK(pages[64].domain == 0xa1 && pages[65].domain == 0xa1);
  }
  proxy.damage = 15;
  CHECK(ag_advise(&ep, ctx, last, PAGE, advice(6, SYSTEM, 0), &progress) == -EPROTO);
  CHECK(!progress.range.completed && page_info(arena, object, 64).advice.priority == 6);
  proxy.damage = 16;
  CHECK(ag_evict(&ep, ctx, last, PAGE, &progress) == -EPROTO);
  CHECK(!progress.range.completed && page_info(arena, object, 64).saved);
  proxy.damage = 17;
  CHECK(ag_evict(&ep, ctx, all, 66 * PAGE, &progress) == -ESTALE);
  CHECK(progress.range.completed == 64 * PAGE && progress.range.version == 3);
  CHECK(progress.evicted_bytes == 64 * PAGE && progress.encoded_bytes == 8 * 256);
  CHECK(page_info(arena, object, 65).domain == SYSTEM);
  arena_close(arena);
}

int main(void) {
  direct();
  responses();
  return pass("managed tier UAPI and checked client replies");
}

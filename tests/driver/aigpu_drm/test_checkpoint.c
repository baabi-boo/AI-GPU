// SPDX-License-Identifier: Apache-2.0
#include "tier_fixture.h"
#include <aigpu/checkpoint.h>

static void export_all(void) {
  struct arena arena = arena_open(PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  struct drm_aigpu_page_image image;
  struct drm_aigpu_fault pending, observed;
  struct ag_tier_progress progress;
  struct ag_progress io;
  struct drm_aigpu_cache initial, final;
  struct drm_aigpu_memory before, after;
  struct drm_aigpu_query query;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 6 * PAGE);
  struct drm_aigpu_range whole = range(object, 0, 0);
  __u8 bytes[6 * PAGE], expected[6 * PAGE] = {0};
  __u64 version;
  unsigned int i;

  INIT(query);
  CHECK(!CALL(arena.file, QUERY, query));
  CHECK(query.capabilities & DRM_AIGPU_CAP_PAGE_IMAGE);
  resident(arena, object, 0, 2, SYSTEM);
  resident(arena, object, 2, 1, LOCAL);
  for (i = 0; i < PAGE; ++i) {
    expected[i] = i ^ (i >> 6);
    expected[PAGE + i] = 7;
    expected[PAGE * 2 + i] = i % 9;
  }
  put(arena, whole, expected, 3 * PAGE);
  CHECK(!ag_evict(ep, ctx, whole, 2 * PAGE, &progress));
  CHECK(progress.evicted_bytes == 2 * PAGE && progress.encoded_bytes == PAGE + 256);
  resident(arena, object, 3, 2, SYSTEM);
  CHECK(!ag_evict(ep, ctx, range(object, 4 * PAGE, 0), PAGE, &progress));
  CHECK(progress.evicted_bytes == PAGE && !progress.encoded_bytes);
  CHECK(!ag_advise(ep, ctx, whole, 6 * PAGE, advice(3, LOCAL, DRM_AIGPU_RETAIN), &progress));
  version = progress.range.version;
  CHECK(!ag_buffer_seal(ep, ctx, object));
  CHECK(ag_download(ep, ctx, range(object, 5 * PAGE, 0), bytes, 1, &io) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &pending));
  before = accounting(arena);
  initial = cache_info(arena);
  for (i = 0; i < 6; ++i) {
    struct drm_aigpu_page snapshot = page_info(arena, object, i);
    struct drm_aigpu_range r = range(object, PAGE * i, version);

    CHECK(!ag_export_page(ep, ctx, r, &image));
    CHECK(image.range.version == version && image.object_bytes == sizeof(bytes));
    CHECK(image.access == READ && image.domain == MANAGED);
    CHECK(image.stamp == initial.stamp && !memcmp(&image.page, &snapshot, sizeof(snapshot)));
    CHECK(!ag_unpack_page(&image.block, bytes + PAGE * i, PAGE));
    CHECK(!memcmp(bytes + PAGE * i, expected + PAGE * i, PAGE));
  }
  CHECK(!memcmp(bytes, expected, sizeof(bytes)));
  memset(bytes, 0xa5, sizeof(bytes));
  CHECK(!ag_inspect_bytes(ep, ctx, range(object, 7, version), bytes, sizeof(bytes) - 8, &io));
  CHECK(io.completed == sizeof(bytes) - 8 && io.version == version);
  CHECK(!memcmp(bytes, expected + 7, io.completed));
  CHECK(bytes[io.completed] == 0xa5);
  CHECK(ag_export_page(ep, ctx, range(object, 0, version + 1), &image) == -ESTALE);
  CHECK(!ag_pending_fault(ep, ctx, &observed));
  CHECK(!memcmp(&observed, &pending, sizeof(observed)));
  final = cache_info(arena);
  after = accounting(arena);
  CHECK(!memcmp(&initial, &final, sizeof(initial)));
  CHECK(!memcmp(&before, &after, sizeof(before)));
  CHECK(!ag_cancel_fault(ep, &pending));
  arena_close(arena);
}

static void fixed(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  struct drm_aigpu_page_image image;
  struct ag_mock_file *foreign = client(arena.device, 100, 1);
  struct ag_endpoint other = bind_client(foreign);
  __u64 ctx = arena.context;
  __u32 domain;

  for (domain = SYSTEM; domain <= LOCAL; ++domain) {
    __u64 object = allocate(arena, domain, PAGE);
    __u64 version = zero_or_fill(arena, object, 0, 1, 0x11223344);
    struct drm_aigpu_range r = range(object, 0, version);
    struct drm_aigpu_memory before = accounting(arena);
    struct drm_aigpu_memory after;
    __u32 values[PAGE / 4];
    unsigned int i;

    CHECK(!ag_export_page(ep, ctx, r, &image));
    CHECK(image.access == RW && image.domain == domain && image.page.domain == domain);
    CHECK(!image.page.stamp && !image.page.marks && !image.page.saved && !image.page.encoded);
    CHECK(image.block.bytes == 256 && image.block.repeated == UINT64_MAX);
    CHECK(!ag_unpack_page(&image.block, values, sizeof(values)));
    for (i = 0; i < PAGE / 4; ++i) {
      CHECK(values[i] == 0x11223344);
    }
    CHECK(ag_export_page(&other, ctx, r, &image) == -ENOENT);
    after = accounting(arena);
    CHECK(!memcmp(&before, &after, sizeof(before)));
    INIT(image);
    image.context = ctx;
    image.range = r;
    image.header.flags = 1;
    CHECK(CALL(arena.file, PAGE_IMAGE, image) == -EINVAL);
    image.header.flags = 0;
    image.range.offset = 1;
    CHECK(CALL(arena.file, PAGE_IMAGE, image) == -EINVAL);
    image.range.offset = PAGE;
    CHECK(CALL(arena.file, PAGE_IMAGE, image) == -ERANGE);
    image.range.offset = 0;
    image.range.object = 0;
    CHECK(CALL(arena.file, PAGE_IMAGE, image) == -EINVAL);
  }
  CHECK(!ag_mock_close(foreign));
  arena_close(arena);
}

struct proxy {
  struct arena arena;
  unsigned int damage;
  unsigned int at;
  unsigned int calls;
};

static int intercept(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct proxy *p = opaque;
  struct drm_aigpu_page_image *image = payload;
  int rc = ag_mock_ioctl(p->arena.file, command, payload, bytes);

  CHECK(command == DRM_IOCTL_AIGPU_PAGE_IMAGE);
  if (rc || p->calls++ != p->at) {
    return rc;
  }
  switch (p->damage) {
  case 0:
    ++image->context;
    break;
  case 1:
    ++image->range.object;
    break;
  case 2:
    image->range.offset += PAGE;
    break;
  case 3:
    image->range.version = 0;
    break;
  case 4:
    ++image->range.version;
    break;
  case 5:
    image->object_bytes = 1;
    break;
  case 6:
    image->domain = 0;
    break;
  case 7:
    image->access = WRITE;
    break;
  case 8:
    image->page.marks = DRM_AIGPU_MARK_DIRTY;
    break;
  case 9:
    image->page.stamp = image->stamp + 1;
    break;
  case 10:
    image->block.data[PAGE - 1] = 9;
    break;
  case 11:
    image->block.repeated ^= 1;
    break;
  case 12:
    image->page.encoded = 0;
    break;
  case 13:
    image->page = (struct drm_aigpu_page){0};
    break;
  case 14:
    image->object_bytes += PAGE;
    break;
  case 15:
    zero_or_fill(p->arena, image->range.object, 1, 1, 19);
    break;
  default:
    CHECK(0);
  }
  return 0;
}

static void checked_client(void) {
  struct arena arena = arena_open(0, 2 * PAGE);
  __u64 object = allocate(arena, MANAGED, 2 * PAGE);
  __u64 version, ctx = arena.context;
  struct drm_aigpu_page_image image = {0};
  struct proxy proxy = { .arena = arena };
  struct ag_endpoint ep = { .opaque = &proxy, .request = intercept };
  struct ag_tier_progress saved;
  struct ag_progress io;
  struct drm_aigpu_range r;
  __u8 bytes[PAGE] = {0};

  resident(arena, object, 0, 2, SYSTEM);
  version = zero_or_fill(arena, object, 0, 2, 0x33333333);
  r = range(object, 0, version);
  CHECK(!ag_evict(&arena.endpoint, ctx, r, PAGE, &saved));
  for (proxy.damage = 0; proxy.damage < 14; ++proxy.damage) {
    proxy.calls = 0;
    CHECK(ag_export_page(&ep, ctx, r, &image) == -EPROTO && !image.context);
  }
  CHECK(ag_export_page(&ep, 0, r, &image) == -EINVAL);
  CHECK(ag_export_page(&ep, ctx, r, NULL) == -EINVAL);
  CHECK(ag_export_page(&ep, ctx, range(object, 1, 0), &image) == -EINVAL);
  CHECK(ag_inspect_bytes(&ep, ctx, r, NULL, 1, &io) == -EINVAL);
  CHECK(ag_inspect_bytes(&ep, ctx, r, bytes, 0, &io) == -EINVAL);
  CHECK(ag_inspect_bytes(&ep, ctx, r, bytes, PAGE, NULL) == -EINVAL);
  CHECK(ag_inspect_bytes(&ep, ctx, range(object, UINT64_MAX, 0), bytes, 1, &io) == -EINVAL);
  CHECK(ag_inspect_bytes(&arena.endpoint, ctx, range(object, PAGE + 1, 0), bytes, PAGE, &io) == -ERANGE);
  CHECK(!io.completed && !io.version && !bytes[0]);
  proxy.damage = 14;
  proxy.at = 1;
  proxy.calls = 0;
  r.offset = PAGE - 3;
  CHECK(ag_inspect_bytes(&ep, ctx, r, bytes, PAGE, &io) == -EPROTO);
  CHECK(io.completed == 3 && io.version == version && bytes[2] == 0x33 && !bytes[3]);
  proxy.damage = 15;
  proxy.at = 0;
  proxy.calls = 0;
  r.version = 0;
  CHECK(ag_inspect_bytes(&ep, ctx, r, bytes, PAGE, &io) == -ESTALE);
  CHECK(io.completed == 3 && io.version == version && bytes[2] == 0x33 && !bytes[3]);
  arena_close(arena);
}

int main(void) {
  export_all();
  fixed();
  checked_client();
  return pass("coherent page image, no-fault inspection and stale prefix");
}

// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"

static void faults(void) {
  struct arena arena = arena_open(PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 a = allocate(arena, MANAGED, 6 * PAGE);
  __u64 revision = 1;
  struct ag_progress progress;
  struct drm_aigpu_fault first, repeated, second;
  struct drm_aigpu_memory info;
  struct ag_event_batch events;
  __u64 version;
  unsigned char value = 17;

  CHECK(!apply(arena, &revision, map(PAGE, 3 * PAGE, a, PAGE, RW)));
  info = accounting(arena);
  CHECK(info.managed_bytes == 6 * PAGE && !info.system_bytes && !info.local_bytes);
  CHECK(lookup(arena, revision, PAGE, READ, 0).domain == MANAGED);
  CHECK(ag_pending_fault(ep, ctx, &first) == -ENOENT);
  CHECK(!ag_events_read(ep, 0, &events));
  CHECK(!ag_events_ack(ep, events.cursor));
  CHECK(ag_mock_poll(arena.file, 0) == -ETIMEDOUT);
  CHECK(ag_download(ep, ctx, range(0, PAGE + 5, revision), &value, 1, &progress) == -EAGAIN);
  CHECK(progress.completed == 0 && value == 17);
  CHECK(!ag_mock_poll(arena.file, 0));
  CHECK(!ag_pending_fault(ep, ctx, &first));
  CHECK(first.ticket == 1 && first.object == a && first.context == ctx);
  CHECK(first.address == PAGE + 5 && first.revision == revision && first.page_offset == PAGE);
  CHECK(first.access == READ && !first.repeats);
  CHECK(ag_fill(ep, ctx, range(a, PAGE, 1), &value, 1, PAGE, NULL) == -EAGAIN);
  CHECK(ag_download(ep, ctx, range(a, 0, 1), &value, 1, &progress) == -EBUSY);
  CHECK(!ag_pending_fault(ep, ctx, &repeated));
  CHECK(first.ticket == repeated.ticket && repeated.repeats == 1);
  CHECK(repeated.address == first.address && repeated.access == READ);
  CHECK(ag_resolve(ep, &first, MANAGED) == -EINVAL);
  CHECK(!ag_resolve(ep, &first, LOCAL));
  CHECK(ag_resolve(ep, &first, LOCAL) == -ESTALE);
  CHECK(ag_cancel_fault(ep, &first) == -ESTALE);
  CHECK(ag_pending_fault(ep, ctx, &first) == -ENOENT);
  CHECK(!ag_events_read(ep, events.cursor, &events));
  CHECK(events.count == 2);
  CHECK(events.records[0].type == DRM_AIGPU_EVENT_FAULT);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_RESOLVED);
  CHECK(events.records[0].value == first.ticket && events.records[1].value == first.ticket);
  CHECK(ag_fill(ep, ctx, range(0, PAGE, revision), &value, 1, 2 * PAGE, NULL) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &second));
  CHECK(second.ticket == 2 && second.page_offset == 2 * PAGE);
  CHECK(second.address == 2 * PAGE && second.access == WRITE);
  CHECK(ag_resolve(ep, &second, LOCAL) == -EDQUOT);
  CHECK(ag_cancel_fault(ep, &first) == -ESTALE);
  CHECK(!lookup(arena, revision, PAGE, 0, 0).marks);
  CHECK(!accounting(arena).written_bytes);
  CHECK(!ag_resolve(ep, &second, SYSTEM));
  get(arena, range(a, PAGE, 1), &value, 1);
  CHECK(!value);
  value = 106;
  CHECK(!ag_fill(ep, ctx, range(0, PAGE, revision), &value, 1, 2 * PAGE, &version));
  CHECK(version == revision);
  CHECK(ag_fill(ep, ctx, range(a, 0, 1), &value, 1, 1, NULL) == -ESTALE);
  CHECK(ag_fill(ep, ctx, range(a, 0, 2), &value, 1, 1, NULL) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &first));
  CHECK(!first.address && !first.revision && !first.page_offset && first.access == WRITE);
  CHECK(!apply(arena, &revision, protect(PAGE, PAGE, READ)));
  CHECK(!ag_cancel_fault(ep, &first));
  CHECK(ag_fill(ep, ctx, range(0, 3 * PAGE, 0), &value, 1, 1, NULL) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &second));
  CHECK(!apply(arena, &revision, unmap(3 * PAGE, PAGE)));
  CHECK(ag_cancel_fault(ep, &second) == -ESTALE);
  CHECK(ag_pending_fault(ep, ctx, &first) == -ENOENT);
  CHECK(ag_download(ep, ctx, range(a, 0, 2), &value, 1, &progress) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &first));
  CHECK(!ag_prefetch(ep, ctx, range(a, 0, 2), PAGE, SYSTEM, &progress));
  CHECK(ag_cancel_fault(ep, &first) == -ESTALE);
  CHECK(ag_pending_fault(ep, ctx, &first) == -ENOENT);
  info = accounting(arena);
  CHECK(info.fault_count == 5 && info.local_bytes == PAGE && info.system_bytes == 2 * PAGE);
  CHECK(!ag_events_read(ep, events.cursor, &events));
  CHECK(events.count == 8 && events.records[7].type == DRM_AIGPU_EVENT_RESOLVED);
  CHECK(events.records[3].type == DRM_AIGPU_EVENT_CANCELED);
  CHECK(events.records[5].type == DRM_AIGPU_EVENT_CANCELED);
  arena_close(arena);
}

static void migration(void) {
  struct arena arena = arena_open(2 * PAGE, 3 * PAGE);
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 5 * PAGE);
  __u64 host = allocate(arena, SYSTEM, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  struct drm_aigpu_range all = range(object, 0, 1);
  struct ag_progress progress;
  struct ag_page_status pages[5];
  struct drm_aigpu_fault fault;
  struct drm_aigpu_memory info;
  unsigned char input[2 * PAGE];
  unsigned char output[2 * PAGE];
  size_t i;

  CHECK(ag_prefetch(ep, ctx, range(host, 0, 0), PAGE, LOCAL, &progress) == -EINVAL);
  CHECK(ag_prefetch(ep, ctx, range(object, 1, 0), PAGE, LOCAL, &progress) == -EINVAL);
  CHECK(ag_prefetch(ep, ctx, all, 5 * PAGE, SYSTEM, &progress) == -EDQUOT);
  CHECK(ag_prefetch(ep, ctx, all, PAGE, MANAGED, &progress) == -EINVAL);
  CHECK(ag_prefetch(ep, ctx, all, PAGE, 0, &progress) == -EINVAL);
  CHECK(ag_prefetch(ep, ctx, all, 6 * PAGE, SYSTEM, &progress) == -ERANGE);
  CHECK(!ag_prefetch(ep, ctx, all, 2 * PAGE, SYSTEM, &progress));
  CHECK(progress.version == 1 && progress.completed == 2 * PAGE);
  for (i = 0; i < sizeof(input); ++i) {
    input[i] = (unsigned char)(17 * i + i / 4091);
  }
  put(arena, all, input, sizeof(input));
  CHECK(ag_prefetch(ep, ctx, all, PAGE, LOCAL, &progress) == -ESTALE);
  all.version = 9;
  CHECK(!ag_prefetch(ep, ctx, all, PAGE, LOCAL, &progress));
  CHECK(progress.version == 9);
  CHECK(!ag_pages(ep, ctx, all, 5, 0, pages, &progress));
  CHECK(pages[0].domain == LOCAL && pages[1].domain == SYSTEM);
  CHECK(pages[0].marks == 3 && pages[1].marks == 3);
  CHECK(ag_prefetch(ep, ctx, all, 3 * PAGE, LOCAL, &progress) == -EDQUOT);
  CHECK(!ag_pages(ep, ctx, all, 5, 0, pages, &progress));
  CHECK(pages[1].domain == SYSTEM && !pages[2].domain);
  CHECK(accounting(arena).migrated_bytes == PAGE);
  CHECK(!ag_prefetch(ep, ctx, all, 2 * PAGE, LOCAL, &progress));
  CHECK(!ag_prefetch(ep, ctx, all, 2 * PAGE, LOCAL, &progress));
  CHECK(accounting(arena).migrated_bytes == 2 * PAGE);
  get(arena, all, output, sizeof(output));
  CHECK(!memcmp(input, output, sizeof(input)));
  CHECK(!ag_discard(ep, ctx, all, PAGE, &progress));
  CHECK(progress.version == 10);
  CHECK(ag_discard(ep, ctx, all, PAGE, &progress) == -ESTALE);
  all.version = 10;
  CHECK(!ag_discard(ep, ctx, all, PAGE, &progress));
  CHECK(progress.version == 10);
  CHECK(ag_download(ep, ctx, all, output, 1, &progress) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &fault));
  CHECK(!ag_resolve(ep, &fault, SYSTEM));
  get(arena, all, output, sizeof(output));
  for (i = 0; i < PAGE; ++i) {
    CHECK(output[i] == 0 && output[PAGE + i] == input[PAGE + i]);
  }
  CHECK(ag_fill(ep, ctx, range(object, 4 * PAGE, 0), input, 1, PAGE, NULL) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &fault));
  CHECK(!ag_buffer_seal(ep, ctx, object));
  CHECK(ag_resolve(ep, &fault, SYSTEM) == -ESTALE);
  CHECK(ag_discard(ep, ctx, all, PAGE, &progress) == -EACCES);
  CHECK(!ag_prefetch(ep, ctx, all, PAGE, LOCAL, &progress));
  CHECK(!ag_buffer_delete(ep, ctx, object));
  info = accounting(arena);
  CHECK(!info.managed_bytes && !info.local_bytes && info.system_bytes == PAGE);
  arena_close(arena);
}

static void batches(void) {
  enum {count = 514};
  struct arena arena = arena_open(511 * PAGE, count * PAGE);
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, count * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  struct drm_aigpu_range all = range(object, 0, 0);
  struct ag_page_status status[count];
  struct ag_progress progress;
  struct drm_aigpu_bo other;
  struct drm_aigpu_memory info;
  struct drm_aigpu_fault pending;
  unsigned int page;
  unsigned int i;

  CHECK(ag_prefetch(ep, ctx, all, count * PAGE, LOCAL, &progress) == -EDQUOT);
  CHECK(progress.completed == 256 * PAGE && progress.version == 1);
  CHECK(accounting(arena).local_bytes == 256 * PAGE);
  CHECK(!ag_prefetch(ep, ctx, range(object, 256 * PAGE, 1), (count - 256) * PAGE, SYSTEM, &progress));
  for (page = 0; page < count; ++page) {
    unsigned char value = page % 251 + 1;
    struct drm_aigpu_range selected = range(object, page * PAGE, 0);

    if (page % 3 == 0) {
      put(arena, selected, &value, 1);
    } else if (page % 3 == 1) {
      get(arena, selected, &value, 1);
      CHECK(!value);
    }
  }
  CHECK(!ag_pages(ep, ctx, all, count, 1, status, &progress));
  CHECK(progress.completed == count * PAGE);
  for (page = 0; page < count; ++page) {
    CHECK(status[page].domain == (page < 256 ? LOCAL : SYSTEM));
    CHECK(status[page].marks == (page % 3 == 0 ? 3U : page % 3 == 1 ? 1U : 0U));
  }
  CHECK(!ag_pages(ep, ctx, all, count, 0, status, &progress));
  for (page = 0; page < count; ++page) {
    CHECK(!status[page].marks);
  }
  all.version = progress.version;
  CHECK(!ag_discard(ep, ctx, all, count * PAGE, &progress));
  CHECK(progress.completed == count * PAGE && progress.version == all.version + 3);
  info = accounting(arena);
  CHECK(!info.local_bytes && !info.system_bytes);
  for (i = 0; i < 3; ++i) {
    allocate(arena, MANAGED, info.max_object_bytes);
  }
  allocate(arena, MANAGED, info.max_object_bytes - count * PAGE);
  CHECK(ag_buffer_new(ep, ctx, MANAGED, PAGE, &other) == -ENOSPC);
  CHECK(accounting(arena).managed_bytes == info.max_managed_bytes);
  CHECK(ag_fill(ep, ctx, range(object, 0, 0), status, 1, 1, NULL) == -EAGAIN);
  CHECK(!ag_pending_fault(ep, ctx, &pending));
  CHECK(!ag_buffer_delete(ep, ctx, object));
  CHECK(ag_resolve(ep, &pending, SYSTEM) == -ESTALE);
  arena_close(arena);
}

struct invalid_response {
  struct ag_mock_file *file;
  unsigned int corrupt;
  unsigned int mutation;
};

static int change_response(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct invalid_response *state = opaque;
  int rc = ag_mock_ioctl(state->file, command, payload, bytes);

  if (rc || state->corrupt != command) {
    return rc;
  }
  if (command == DRM_IOCTL_AIGPU_RESIDENCY) {
    struct drm_aigpu_residency *record = payload;

    if (record->operation == DRM_AIGPU_RESIDENCY_GET) {
      record->system[0] |= 1;
      record->local[0] |= 1;
    } else {
      ++record->version;
    }
  } else if (command == DRM_IOCTL_AIGPU_BO) {
    ((struct drm_aigpu_bo *)payload)->access = 0;
  } else if (command == DRM_IOCTL_AIGPU_MEMORY) {
    ((struct drm_aigpu_memory *)payload)->mappings = UINT32_MAX;
  } else if (command == DRM_IOCTL_AIGPU_TRANSFER) {
    struct drm_aigpu_transfer *request = payload;

    if (state->mutation == 1) {
      request->operation = DRM_AIGPU_TRANSFER_UPLOAD;
    } else if (state->mutation == 2) {
      request->width = 1;
    } else {
      ++request->destination.offset;
    }
  }
  return 0;
}

static void protocol(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct invalid_response response = {arena.file, DRM_IOCTL_AIGPU_RESIDENCY, 0};
  struct ag_endpoint endpoint = {&response, change_response};
  __u64 ctx = arena.context;
  __u64 a = allocate(arena, MANAGED, PAGE);
  struct drm_aigpu_range all = range(a, 0, 1);
  struct ag_progress progress = {99, 88};
  struct ag_page_status page;
  struct ag_vm_snapshot snapshot;
  __u64 version = 9000;
  unsigned char byte = 113;

  CHECK(ag_pages(&endpoint, ctx, all, SIZE_MAX, 0, &page, &progress) == -EINVAL);
  CHECK(!progress.completed && !progress.version);
  CHECK(ag_prefetch(&endpoint, ctx, all, PAGE, SYSTEM, &progress) == -EPROTO);
  CHECK(!progress.completed && progress.version == 1);
  CHECK(ag_pages(&endpoint, ctx, all, 1, 0, &page, &progress) == -EPROTO);
  CHECK(!progress.completed && progress.version == 1);
  response.corrupt = DRM_IOCTL_AIGPU_BO;
  CHECK(ag_pages(&endpoint, ctx, all, 1, 0, &page, &progress) == -EPROTO);
  response.corrupt = DRM_IOCTL_AIGPU_MEMORY;
  CHECK(ag_vm_read(&endpoint, ctx, &snapshot) == -EPROTO);
  response.corrupt = DRM_IOCTL_AIGPU_TRANSFER;
  for (response.mutation = 1; response.mutation <= 2; ++response.mutation) {
    CHECK(ag_download(&endpoint, ctx, all, &byte, 1, &progress) == -EPROTO);
    CHECK(byte == 113 && !progress.completed && progress.version == 1);
  }
  response.mutation = 0;
  CHECK(ag_fill(&endpoint, ctx, all, &version, 8, PAGE, &version) == -EPROTO);
  CHECK(version == 9000);
  CHECK(accounting(arena).written_bytes == PAGE);
  arena_close(arena);
}

int main(void) {
  faults();
  migration();
  batches();
  protocol();
  return pass("managed faults, domain migration, page marks, quotas and batch progress");
}

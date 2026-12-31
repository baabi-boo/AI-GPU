// SPDX-License-Identifier: Apache-2.0
#include "service_fixture.h"

static void seed(__u8 *data, size_t bytes) {
  __u32 state = 8791991;
  size_t i;

  for (i = 0; i < bytes; ++i) {
    state = state * 1664525U + 1013904223U;
    data[i] = state >> 24;
  }
}

static void stream(int virtual_io) {
  enum { extent = 101 * PAGE };
  size_t bytes = extent - 41;
  struct arena arena = arena_open(PAGE, 2 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = map_all(arena, MANAGED, extent);
  struct drm_aigpu_range start = virtual_io ? range(0, BASE + 27, 2) : range(object, 27, 1);
  struct ag_pager pager = { policy(EVICT | FALLBACK), 200 };
  struct ag_io_report upload, download;
  struct drm_aigpu_cache cache;
  __u8 *expected = calloc(extent, 1);
  __u8 *output = malloc(extent);

  CHECK(expected && output);
  seed(expected + 27, bytes);
  CHECK(!ag_managed_upload(ep, ctx, start, expected + 27, bytes, &pager, &upload));
  CHECK(upload.range.completed == bytes);
  CHECK(upload.range.version == (virtual_io ? 2 : 405));
  CHECK(upload.service.transactions == 101 && upload.service.last_ticket == 101);
  CHECK(upload.service.committed_bytes == extent && !upload.service.restored_bytes);
  CHECK(upload.service.evicted_bytes == 98 * PAGE && upload.service.deviations >= 1);
  CHECK(upload.service.encoded_bytes <= upload.service.evicted_bytes);
  cache = cache_info(arena);
  CHECK(cache.saved_bytes == 98 * PAGE && cache.encoded_bytes == upload.service.encoded_bytes);
  CHECK(cache.resident_system == 2 * PAGE && cache.resident_local == PAGE);
  start.version = upload.range.version;
  start.offset -= 27;
  CHECK(!ag_managed_download(ep, ctx, start, output, extent, &pager, &download));
  CHECK(!memcmp(output, expected, extent));
  CHECK(download.range.completed == extent && download.range.version == upload.range.version);
  CHECK(download.service.transactions >= 98 && download.service.last_ticket > 101);
  CHECK(download.service.restored_bytes == download.service.committed_bytes);
  CHECK(download.service.evicted_bytes == download.service.restored_bytes);
  cache = cache_info(arena);
  CHECK(cache.saved_bytes == 98 * PAGE);
  CHECK(cache.encoded_bytes == upload.service.encoded_bytes + download.service.encoded_bytes
                             - download.service.reclaimed_bytes);
  CHECK(cache.total_encoded == upload.service.encoded_bytes + download.service.encoded_bytes);
  CHECK(cache.restored_bytes == download.service.restored_bytes);
  free(output);
  free(expected);
  arena_close(arena);
}

static void partial_progress(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = allocate(arena, MANAGED, 4 * PAGE);
  struct drm_aigpu_range start = range(object, 0, 1);
  struct ag_pager pager = { policy(EVICT), 1 };
  struct ag_io_report report;
  struct drm_aigpu_service receipt;
  struct drm_aigpu_fault fault;
  __u8 expected[4 * PAGE], actual[4 * PAGE];

  seed(expected, sizeof(expected));
  CHECK(ag_managed_upload(ep, ctx, start, expected, sizeof(expected), &pager, &report) == -EAGAIN);
  CHECK(report.range.completed == PAGE && report.range.version == 5);
  CHECK(report.service.transactions == 1 && report.service.committed_bytes == PAGE);
  fault = pending(arena);
  CHECK(fault.page_offset == PAGE && fault.access == WRITE && fault.ticket == 2);
  CHECK(ag_managed_upload(ep, ctx, start, expected, sizeof(expected), &pager, &report) == -EBUSY);
  CHECK(!report.range.completed && !report.service.transactions);
  CHECK(!ag_service(ep, &fault, pager.policy, &receipt));
  CHECK(ag_managed_upload(ep, ctx, start, expected, sizeof(expected), &pager, &report) == -ESTALE);
  CHECK(!report.range.completed && !report.service.transactions);
  start = range(object, PAGE, 5);
  pager.budget = 2;
  CHECK(!ag_managed_upload(ep, ctx, start, expected + PAGE, 3 * PAGE, &pager, &report));
  CHECK(report.range.version == 17 && report.range.completed == 3 * PAGE);
  CHECK(report.service.transactions == 2 && report.service.evicted_bytes == 2 * PAGE);
  start = range(object, 0, report.range.version);
  memset(actual, 0x6b, sizeof(actual));
  CHECK(ag_managed_download(ep, ctx, start, actual, sizeof(actual), &pager, &report) == -EAGAIN);
  CHECK(report.range.completed == 2 * PAGE && report.service.transactions == 2);
  CHECK(!memcmp(expected, actual, 2 * PAGE));
  CHECK(actual[2 * PAGE] == 0x6b && actual[4 * PAGE - 1] == 0x6b);
  fault = pending(arena);
  CHECK(fault.page_offset == 2 * PAGE && fault.access == READ);
  CHECK(!ag_cancel_fault(ep, &fault));
  start.offset = report.range.completed;
  CHECK(!ag_managed_download(ep, ctx, start, actual + 2 * PAGE, 2 * PAGE, &pager, &report));
  CHECK(!memcmp(expected, actual, sizeof(actual)));
  CHECK(report.range.version == 17 && report.service.transactions == 2);
  no_fault(arena);
  start.offset = 3 * PAGE - 1;
  CHECK(ag_managed_download(ep, ctx, start, actual, 4, &pager, &report) == -EDQUOT);
  CHECK(!report.service.transactions && !report.range.completed);
  fault = pending(arena);
  CHECK(!ag_cancel_fault(ep, &fault));
  pager.policy.flags |= FALLBACK;
  CHECK(!ag_managed_download(ep, ctx, start, actual, 4, &pager, &report));
  CHECK(report.service.transactions == 1 && report.service.deviations == 1);
  CHECK(!memcmp(expected + start.offset, actual, 4));
  pager.policy.flags |= PREVIEW;
  CHECK(ag_managed_download(ep, ctx, start, actual, 4, &pager, &report) == -EINVAL);
  CHECK(ag_managed_upload(ep, ctx, start, expected, 4, &pager, &report) == -EINVAL);
  CHECK(ag_managed_download(ep, ctx, start, actual, 4, NULL, &report) == -EINVAL);
  arena_close(arena);
}

static void copy_order(__u32 from, __u32 to, __u32 bytes) {
  enum { extent = 160 * PAGE };
  struct arena arena = arena_open(8 * PAGE, 24 * PAGE);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 ctx = arena.context;
  __u64 object = map_all(arena, MANAGED, extent);
  __u64 queue = new_queue(arena, 0, 32);
  struct ag_pager pager = { policy(EVICT | FALLBACK), 256 };
  struct ag_io_report report;
  struct ag_drive_report drive;
  struct ag_batch batch = {0}, original;
  struct ag_batch_cost cost;
  struct ag_ticket ticket;
  __u8 *expected = malloc(extent);
  __u8 *output = malloc(extent);

  CHECK(output && expected && from + bytes <= extent && to + bytes <= extent);
  seed(expected, extent);
  CHECK(!ag_managed_upload(ep, ctx, range(object, 0, 1), expected, extent, &pager, &report));
  CHECK(!ag_batch_managed_move(&batch, BASE + to, BASE + from, bytes));
  CHECK(!ag_batch_measure(&batch, &cost));
  CHECK(cost.copies == batch.commands && cost.copies >= 4 && cost.read_bytes == bytes);
  CHECK(cost.written_bytes == bytes);
  original = batch;
  CHECK(ag_batch_managed_move(&batch, BASE, BASE, 4096 * PAGE) == -ENOSPC);
  CHECK(!memcmp(&batch, &original, sizeof(batch)));
  CHECK(ag_batch_managed_move(&batch, BASE, 0, PAGE) == -EINVAL);
  CHECK(!memcmp(&batch, &original, sizeof(batch)));
  ticket = post(arena, queue, &batch, 2, 0, 1);
  CHECK(ag_drive_managed(ep, &ticket, &pager, 0, &drive) == -ETIMEDOUT);
  CHECK(!drive.sweeps && !drive.service.transactions);
  pager.budget = 0;
  CHECK(ag_drive_managed(ep, &ticket, &pager, 1, &drive) == -EAGAIN);
  CHECK(drive.sweeps == 1 && drive.last.faulted && !drive.service.transactions);
  pager.budget = 32;
  CHECK(ag_drive_managed(ep, &ticket, &pager, 1, &drive) == -ETIMEDOUT);
  CHECK(drive.service.transactions == 1 && drive.sweeps == 1 && !drive.moved);
  CHECK(!ag_drive_managed(ep, &ticket, &pager, 64, &drive));
  CHECK(drive.moved == batch.commands && drive.service.transactions > 0);
  CHECK(drive.attempted == drive.moved + drive.service.transactions);
  CHECK(drive.service.restored_bytes == drive.service.committed_bytes);
  CHECK(info(arena, queue).written_bytes == bytes && info(arena, queue).read_bytes == bytes);
  CHECK(!ag_drive_managed(ep, &ticket, &pager, 0, &drive));
  CHECK(!drive.sweeps && !drive.service.transactions);
  pager.budget = 256;
  memmove(expected + to, expected + from, bytes);
  CHECK(!ag_managed_download(ep, ctx, range(object, 0, 0), output, extent, &pager, &report));
  CHECK(!memcmp(expected, output, extent));
  free(expected);
  free(output);
  arena_close(arena);
}

static void blocked(void) {
  struct arena arena = arena_with_lanes(PAGE, 2 * PAGE, 3);
  struct ag_endpoint *ep = &arena.endpoint;
  struct ag_pager pager = { policy(EVICT), 8 };
  struct ag_drive_report drive;
  struct ag_batch waits = {0}, signal = {0};
  struct ag_ticket waiting, writing;
  __u64 q0 = new_queue(arena, 0, 4);
  __u64 q1 = new_queue(arena, 1, 4);

  map_all(arena, MANAGED, 2 * PAGE);
  CHECK(!ag_batch_wait(&waits, BASE, 42, DRM_AIGPU_COMPARE_EQ));
  CHECK(!ag_batch_signal(&waits, BASE + PAGE, 11));
  waiting = post(arena, q0, &waits, 2, 0, 1);
  CHECK(ag_drive_managed(ep, &waiting, &pager, 8, &drive) == -EINPROGRESS);
  CHECK(drive.sweeps == 2 && drive.last.waiting == 1 && drive.service.transactions == 1);
  CHECK(!ag_batch_signal(&signal, BASE, 42));
  writing = post(arena, q1, &signal, 2, 0, 1);
  CHECK(!ag_drive_managed(ep, &waiting, &pager, 8, &drive));
  CHECK(drive.moved == 3 && drive.service.transactions == 1);
  CHECK(!ag_ticket_status(ep, &writing));
  CHECK(read_value(arena, BASE + PAGE) == 11);
  CHECK(ag_drive_managed(ep, NULL, &pager, 1, &drive) == -EINVAL);
  pager.policy.flags |= PREVIEW;
  CHECK(ag_drive_managed(ep, &writing, &pager, 1, &drive) == -EINVAL);
  arena_close(arena);
}

int main(void) {
  stream(0);
  stream(1);
  partial_progress();
  copy_order(0, 80 * PAGE, 80 * PAGE);
  copy_order(9, 37 * PAGE + 1, 77 * PAGE + 11);
  copy_order(32 * PAGE + 3, 17, 85 * PAGE + 8);
  blocked();
  return pass("managed streaming, queue progress and aliasing virtual moves");
}

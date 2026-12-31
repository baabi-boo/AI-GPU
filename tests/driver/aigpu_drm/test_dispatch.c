// SPDX-License-Identifier: Apache-2.0
#include "queue_fixture.h"

static void cross_lane(void) {
  struct arena arena = arena_with_lanes(PAGE, PAGE, 9);
  __u64 a = new_queue(arena, 0, 8);
  __u64 b = new_queue(arena, 3, 8);
  struct ag_batch batch = {0};
  struct ag_ticket first, last, signal;
  struct drm_aigpu_step s;
  struct drm_aigpu_queue q;
  struct drm_aigpu_inspect record;
  struct ag_event_batch events;
  __u64 ready = 0xbadfacedeadcafe1ULL;

  map_all(arena, LOCAL, PAGE);
  CHECK(!ag_batch_wait(&batch, BASE, ready, DRM_AIGPU_COMPARE_EQ));
  CHECK(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_DMA));
  CHECK(!ag_batch_signal(&batch, BASE + 8, ready + 1));
  last = post(arena, a, &batch, 2, 0, 1);
  first = at(last, 1);
  CHECK(!ag_events_read(&arena.endpoint, 0, &events));
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  s = step(arena, 64);
  CHECK(s.attempted == 1 && s.serviced == 1 && !s.moved && !s.ready && s.waiting == 1);
  CHECK(s.read_bytes == 8 && !s.written_bytes);
  CHECK(!ag_mock_poll(arena.file, 0));
  CHECK(!ag_events_read(&arena.endpoint, events.cursor, &events));
  CHECK(events.count == 1 && events.records[0].type == DRM_AIGPU_EVENT_QUEUE_BLOCKED);
  CHECK(events.records[0].value == a && events.records[0].context == arena.context);
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  CHECK(ag_drive(&arena.endpoint, &last, 20, &s) == -EINPROGRESS);
  CHECK(s.serial == 2 && s.waiting == 1);
  CHECK(ag_mock_poll(arena.file, 0) == -ETIMEDOUT);
  record = inspect(arena, first);
  CHECK(record.has_observation && !record.observed && record.attempts == 2);
  CHECK(record.state == DRM_AIGPU_COMMAND_POSTED && record.last_serial == 2);
  CHECK(record.arg0 == BASE && record.arg1 == ready && !record.arg2);
  memset(&batch, 0, sizeof(batch));
  CHECK(!ag_batch_signal(&batch, BASE + 16, ready));
  CHECK(!ag_batch_move(&batch, BASE, BASE + 16, 8));
  signal = post(arena, b, &batch, 2, 0, 1);
  s = step(arena, 64);
  // Lane 3 signals the staging value. Lane 0 misses once before
  // the copy makes its condition true and then retires all commands.
  CHECK(s.attempted == 6 && s.moved == 5 && s.serviced == 9);
  CHECK(s.serial == 8 && !s.waiting && !s.ready && !s.failed);
  CHECK(s.read_bytes == 24 && s.written_bytes == 24);
  CHECK(!ag_ticket_status(&arena.endpoint, &last));
  CHECK(!ag_ticket_status(&arena.endpoint, &signal));
  CHECK(read_value(arena, BASE) == ready);
  CHECK(read_value(arena, BASE + 8) == ready + 1);
  record = inspect(arena, first);
  CHECK(record.attempts == 4 && record.observed == ready && record.last_serial == 6);
  q = info(arena, a);
  CHECK(q.completed == 3 && q.waits == 3 && !q.misses && q.attempts == 6);
  CHECK(q.read_bytes == 32 && q.written_bytes == 8 && q.last_serial == 8);
  q = info(arena, b);
  CHECK(q.completed == 2 && q.read_bytes == 8 && q.written_bytes == 16);
  CHECK(!ag_events_read(&arena.endpoint, events.cursor, &events));
  CHECK(events.count == 2 && events.records[0].value == b && events.records[1].value == a);
  CHECK(events.records[0].type == DRM_AIGPU_EVENT_QUEUE_IDLE);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_QUEUE_IDLE);
  arena_close(arena);
}

static void comparisons(void) {
  const __u64 samples[] = {0, 1, 2, 0x7fffffffffffffffULL, 1ULL << 63, UINT64_MAX - 1, UINT64_MAX};
  struct arena arena = arena_open(PAGE, PAGE);
  __u32 cmp, x, y;

  map_all(arena, SYSTEM, PAGE);
  for (cmp = 0; cmp <= 3; ++cmp) {
    for (x = 0; x < 7; ++x) {
      write_value(arena, BASE, samples[x]);
      for (y = 0; y < 7; ++y) {
        struct ag_batch batch = {0};
        __u64 q = new_queue(arena, 0, 4);
        int truth[] = {samples[x] == samples[y], samples[x] >= samples[y],
                       samples[x] > samples[y], samples[x] != samples[y]};
        struct ag_ticket ticket;
        struct drm_aigpu_inspect record;

        CHECK(!ag_batch_wait(&batch, BASE, samples[y], cmp));
        ticket = post(arena, q, &batch, 2, 0, 1);
        CHECK(ag_drive(&arena.endpoint, &ticket, 1, NULL) == (truth[cmp] ? 0 : -EINPROGRESS));
        record = inspect(arena, ticket);
        CHECK(record.observed == samples[x] && record.has_observation);
        CHECK(record.state == (truth[cmp] ? DRM_AIGPU_COMMAND_COMPLETE : DRM_AIGPU_COMMAND_POSTED));
        CHECK(!ag_queue_abort(&arena.endpoint, arena.context, q));
        CHECK(ag_ticket_status(&arena.endpoint, &ticket) == (truth[cmp] ? 0 : -ECANCELED));
        CHECK(!ag_queue_delete(&arena.endpoint, arena.context, q));
      }
    }
  }
  arena_close(arena);
}

static void fairness(void) {
  struct arena arena = arena_with_lanes(PAGE, PAGE, UINT64_MAX);
  struct ag_batch batch = {0};
  struct ag_ticket tickets[64];
  struct drm_aigpu_step s;
  __u32 i;

  map_all(arena, LOCAL, PAGE);
  CHECK(!ag_batch_wait(&batch, BASE, 7, DRM_AIGPU_COMPARE_EQ));
  CHECK(!ag_batch_fence(&batch, 3));
  for (i = 0; i < 64; ++i) {
    __u64 q = new_queue(arena, i, 4);

    tickets[i] = post(arena, q, &batch, 2, 0, 1);
  }
  s = step(arena, 17);
  CHECK(s.serviced == (1ULL << 17) - 1 && s.waiting == s.serviced);
  CHECK(s.ready == ~s.serviced && !s.moved);
  s = step(arena, 47);
  CHECK(s.serviced == UINT64_MAX << 17 && s.waiting == UINT64_MAX && !s.ready);
  CHECK(!s.moved && s.serial == 64);
  write_value(arena, BASE, 7);
  CHECK(ag_drive(&arena.endpoint, &tickets[0], 1, &s) == -ETIMEDOUT);
  CHECK(s.serial == 128 && s.serviced == UINT64_MAX && s.moved == 64 && s.ready == UINT64_MAX);
  CHECK(!ag_drive(&arena.endpoint, &tickets[63], 1, &s));
  CHECK(s.serial == 192 && s.serviced == UINT64_MAX && s.moved == 64 && !s.ready);
  for (i = 0; i < 64; ++i) {
    CHECK(!ag_ticket_status(&arena.endpoint, &tickets[i]));
    CHECK(inspect(arena, tickets[i]).last_serial == 129 + i);
  }
  arena_close(arena);
}

static void stale(void) {
  struct arena arena = arena_with_lanes(2 * PAGE, PAGE, 3);
  struct ag_batch batch = {0};
  __u64 q = new_queue(arena, 0, 4);
  __u64 p = new_queue(arena, 1, 4);
  __u64 old = map_all(arena, LOCAL, PAGE);
  __u64 fresh = allocate(arena, LOCAL, PAGE);
  struct drm_aigpu_binding changes[] = {unmap(BASE, PAGE), map(BASE, PAGE, fresh, 0, RW)};
  struct ag_ticket failed, canceled, ok;
  struct drm_aigpu_step s;
  __u64 revision = 2;

  CHECK(!ag_batch_fence(&batch, 3));
  CHECK(!ag_batch_signal(&batch, BASE, 11));
  canceled = post(arena, q, &batch, 2, 0, 1);
  failed = at(canceled, 1);
  CHECK(!ag_vm_apply(&arena.endpoint, arena.context, &revision, changes, 2));
  CHECK(!ag_buffer_delete(&arena.endpoint, arena.context, old));
  memset(&batch, 0, sizeof(batch));
  CHECK(!ag_batch_signal(&batch, BASE + 8, 13));
  ok = post(arena, p, &batch, revision, 0, 1);
  CHECK(!ag_drive(&arena.endpoint, &ok, 1, &s));
  CHECK(s.failed == 1 && s.attempted == 2 && s.moved == 1 && s.written_bytes == 8);
  CHECK(!read_value(arena, BASE) && read_value(arena, BASE + 8) == 13);
  CHECK(info(arena, q).state == DRM_AIGPU_QUEUE_FAILED);
  CHECK(ag_ticket_status(&arena.endpoint, &failed) == -ESTALE);
  CHECK(ag_ticket_status(&arena.endpoint, &canceled) == -ECANCELED);
  CHECK(inspect(arena, failed).state == DRM_AIGPU_COMMAND_FAILED);
  CHECK(inspect(arena, canceled).state == DRM_AIGPU_COMMAND_CANCELED);
  CHECK(!ag_queue_abort(&arena.endpoint, arena.context, q));
  CHECK(ag_ticket_status(&arena.endpoint, &failed) == -ESTALE);
  CHECK(!ag_queue_delete(&arena.endpoint, arena.context, q));
  arena_close(arena);
}

static void managed(void) {
  struct arena arena = arena_with_lanes(2 * PAGE, 2 * PAGE, 5);
  __u64 object = map_all(arena, MANAGED, 4 * PAGE);
  __u64 a = new_queue(arena, 0, 8);
  __u64 b = new_queue(arena, 2, 8);
  struct ag_batch batch = {0};
  struct ag_ticket first, second;
  struct drm_aigpu_step s;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_queue q;

  CHECK(!ag_batch_signal(&batch, BASE, 0xfeedbeefULL));
  CHECK(!ag_batch_move(&batch, BASE + 2 * PAGE, BASE, PAGE + 1));
  first = post(arena, a, &batch, 2, 0, 1);
  memset(&batch, 0, sizeof(batch));
  CHECK(!ag_batch_signal(&batch, BASE + PAGE, 37));
  second = post(arena, b, &batch, 2, 0, 1);
  s = step(arena, 64);
  CHECK(s.faulted == 5 && !s.moved && s.attempted == 2 && !s.read_bytes && !s.written_bytes);
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.ticket == 1 && fault.address == BASE && fault.object == object && fault.access == WRITE);
  CHECK(info(arena, a).fault_ticket == 1 && info(arena, b).fault_ticket == 1);
  CHECK(!ag_cancel_fault(&arena.endpoint, &fault));
  CHECK(ag_drive(&arena.endpoint, &first, 1, NULL) == -EINPROGRESS);
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.ticket == 2 && !fault.page_offset);
  CHECK(!ag_resolve(&arena.endpoint, &fault, SYSTEM));
  s = step(arena, 64);
  CHECK(s.moved == 1 && s.faulted == 5 && s.written_bytes == 8);
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.page_offset == PAGE && fault.access == WRITE && fault.repeats == 1);
  CHECK(!ag_resolve(&arena.endpoint, &fault, SYSTEM));
  s = step(arena, 64);
  CHECK(s.moved == 1 && s.faulted == 1 && s.written_bytes == 8);
  CHECK(!ag_ticket_status(&arena.endpoint, &second));
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.page_offset == PAGE * 2 && fault.access == WRITE);
  CHECK(!ag_resolve(&arena.endpoint, &fault, LOCAL));
  s = step(arena, 64);
  CHECK(!s.moved && s.faulted == 1 && !s.written_bytes && !s.read_bytes);
  CHECK(!read_value(arena, BASE + PAGE * 2));
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.page_offset == PAGE * 3);
  CHECK(!ag_resolve(&arena.endpoint, &fault, LOCAL));
  CHECK(!ag_drive(&arena.endpoint, &first, 1, &s));
  CHECK(s.read_bytes == PAGE + 1 && s.written_bytes == PAGE + 1);
  CHECK(read_value(arena, BASE + PAGE * 2) == 0xfeedbeefULL);
  CHECK(read_value(arena, BASE + PAGE * 3) == 37);
  q = info(arena, a);
  CHECK(q.misses == 5 && q.completed == 2 && q.attempts == 7 && !q.fault_ticket);
  arena_close(arena);
}

static void movement(void) {
  enum { bytes = 1U << 20 };
  struct arena arena = arena_open(bytes, PAGE);
  __u64 object = map_all(arena, LOCAL, bytes);
  __u64 q = new_queue(arena, 0, 64);
  struct ag_batch batch = {0};
  struct ag_box source = {BASE + 29, 440, 4001};
  struct ag_box destination = {BASE + bytes - 9000, 402, 4013};
  struct ag_ticket done;
  struct ag_batch_cost cost;
  struct drm_aigpu_queue observed;
  __u8 *expected = malloc(bytes);
  __u8 *actual = malloc(bytes);
  __u64 pattern = 0x08112f3944b1cc9dULL;
  unsigned int i, y, z;

  CHECK(expected && actual);
  for (i = 0; i < bytes; ++i) {
    expected[i] = (i * i * 37) ^ (i >> 4) ^ (i >> 16);
  }
  put(arena, range(object, 0, 0), expected, bytes);
  memmove(expected + 13, expected, 750111);
  CHECK(!ag_batch_move(&batch, BASE + 13, BASE, 750111));
  memmove(expected + 19, expected + 339, 640211);
  CHECK(!ag_batch_move(&batch, BASE + 19, BASE + 339, 640211));
  CHECK(!ag_batch_fill64(&batch, BASE + 670000, pattern, 300008));
  for (i = 0; i < 300008; ++i) {
    expected[670000 + i] = pattern >> (8 * (i % 8));
  }
  CHECK(!ag_batch_blit(&batch, &destination, &source, 400, 4, 2));
  for (z = 0; z < 2; ++z) {
    for (y = 0; y < 4; ++y) {
      memcpy(expected + (destination.address - BASE) + z * 4013 + y * 402,
             expected + 29 + z * 4001 + y * 440, 400);
    }
  }
  CHECK(!ag_batch_measure(&batch, &cost));
  done = post(arena, q, &batch, 2, 0, 1);
  CHECK(!ag_drive(&arena.endpoint, &done, 1, NULL));
  observed = info(arena, q);
  CHECK(observed.read_bytes == cost.read_bytes && observed.written_bytes == cost.written_bytes);
  get(arena, range(object, 0, 0), actual, bytes);
  CHECK(!memcmp(actual, expected, bytes));
  free(actual);
  free(expected);
  arena_close(arena);
}

int main(void) {
  cross_lane();
  comparisons();
  fairness();
  stale();
  managed();
  movement();
  return pass("round-robin progress, retries, isolation and strided moves");
}

// SPDX-License-Identifier: Apache-2.0
#include "health_fixture.h"
#include "queue_fixture.h"

static int transition(struct station station, __u64 revision, __u32 slot, __u32 command) {
  struct drm_aigpu_slice request;

  INIT(request);
  request.revision = revision;
  request.index = slot;
  request.operation = command;
  return CALL(station.admin, SLICE, request);
}

static __u32 context_status(struct arena arena) {
  struct drm_aigpu_context context;

  INIT(context);
  context.operation = DRM_AIGPU_CONTEXT_GET;
  context.handle = arena.context;
  CHECK(!CALL(arena.file, CONTEXT, context));
  return context.state;
}

static struct arena join(struct station station, __u64 revision, __u32 slot) {
  struct arena arena = { .device = station.device };
  struct drm_aigpu_context context = create(revision, slot, 1ULL << (8 * slot));

  arena.file = client(station.device, slot + 100, 0);
  arena.endpoint = bind_client(arena.file);
  CHECK(!CALL(arena.file, CONTEXT, context));
  arena.context = context.handle;
  return arena;
}

static void leave(struct arena arena) {
  CHECK(!ag_release(&arena.endpoint, arena.context));
  CHECK(!ag_mock_close(arena.file));
}

static void selective(void) {
  struct station station = start_station();
  struct drm_aigpu_layout layout = divide(3, 1);
  struct drm_aigpu_health first, next;
  struct drm_aigpu_quarantine subset = { .channels = 2 };
  struct ag_snapshot snapshot;
  struct ag_event_batch events;
  struct arena a, b, c;
  struct ag_ticket ticket;
  struct ag_batch batch = {0};
  struct ag_mock_executor *worker;
  struct ag_executor_stats stats;
  __u64 queue, generation = 0;

  CHECK(!CALL(station.admin, LAYOUT, layout));
  a = join(station, 2, 0);
  b = join(station, 2, 1);
  c = join(station, 2, 2);
  map_all(a, SYSTEM, PAGE);
  map_all(b, SYSTEM, PAGE);
  map_all(c, SYSTEM, PAGE);

  // The blocked command must terminate when its physical channel fails.
  queue = new_queue(b, 8, 8);
  CHECK(!ag_batch_wait(&batch, BASE, 1, DRM_AIGPU_COMPARE_EQ));
  ticket = post(b, queue, &batch, 2, 0, 1);
  CHECK(!ag_events_read(&b.endpoint, 0, &events));
  CHECK(!ag_events_ack(&b.endpoint, events.cursor));
  CHECK(!ag_mock_executor_start(b.file, b.context, &worker));
  CHECK(!ag_mock_poll(b.file, 5000));
  CHECK(info(b, queue).blocked == DRM_AIGPU_WAIT_VALUE);
  first = collect(station, ecc(1, DRM_AIGPU_ECC_UNCORRECTABLE, DRM_AIGPU_UNIT_CHANNEL, 1));
  CHECK(ag_mock_wait(b.file, &ticket, 5000) == -EIO);
  CHECK(!ag_mock_executor_stop(worker, &stats));
  CHECK(stats.exited && !stats.completed && (stats.result == 0 || stats.result == -EIO));
  CHECK(first.last.affected_slices == 2 && first.quarantined.channels == 2);
  CHECK(!first.quarantined.global && !first.quarantined.clusters && !first.quarantined.cache_banks);
  CHECK(context_status(a) == DRM_AIGPU_CONTEXT_READY);
  CHECK(context_status(b) == DRM_AIGPU_CONTEXT_LOST);
  CHECK(context_status(c) == DRM_AIGPU_CONTEXT_READY);
  CHECK(!ag_events_read(&b.endpoint, events.cursor, &events));
  CHECK(events.count == 3 && events.records[0].type == DRM_AIGPU_EVENT_QUEUE_BLOCKED);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_LOST && events.records[1].context == b.context);
  CHECK(events.records[2].type == DRM_AIGPU_EVENT_QUARANTINE && events.records[2].slice == 1);
  CHECK(events.records[2].value == first.generation);
  CHECK(!ag_events_read(&a.endpoint, 0, &events));
  CHECK(events.count > 0);
  for (__u32 i = 0; i < events.count; ++i) {
    CHECK(events.records[i].type != DRM_AIGPU_EVENT_QUARANTINE);
    CHECK(events.records[i].type != DRM_AIGPU_EVENT_HEALTH);
  }

  // Unaffected contexts retain both their mappings and their contents.
  write_value(a, BASE, 0x1234);
  write_value(c, BASE, 0x5678);
  CHECK(read_value(a, BASE) == 0x1234 && read_value(c, BASE) == 0x5678);
  CHECK(ag_recover(&station.api, &first, &subset, &generation) == -EAGAIN);
  next = collect(station, ecc(2, DRM_AIGPU_ECC_POISON, DRM_AIGPU_UNIT_CLUSTER, 4));
  CHECK(next.last.affected_slices == 6 && next.quarantined.clusters == 16);
  CHECK(context_status(c) == DRM_AIGPU_CONTEXT_LOST);
  CHECK(ag_recover(&station.api, &first, &subset, &generation) == -ESTALE);
  CHECK(ag_recover(&station.api, &next, &subset, &generation) == -EBUSY);
  CHECK(transition(station, 2, 1, DRM_AIGPU_SLICE_RESUME) == -EBUSY);
  leave(b);
  CHECK(transition(station, 2, 1, DRM_AIGPU_SLICE_RESUME) == -EIO);
  CHECK(!generation && !ag_recover(&station.api, &next, &subset, &generation));
  CHECK(generation == next.generation + 1);
  CHECK(!ag_snapshot_read(&station.api, &snapshot));
  CHECK(snapshot.slices[1].state == DRM_AIGPU_SLICE_FAULTED);
  CHECK(!transition(station, 2, 1, DRM_AIGPU_SLICE_RESUME));
  b = join(station, 2, 1);
  first = health(station);
  CHECK(first.generation == generation && first.recoveries == 1 && !first.quarantined.channels);
  CHECK(first.last.quarantined.channels == 2 && first.quarantined.clusters == 16);
  leave(c);
  CHECK(ag_recover(&station.api, &first, &first.quarantined, NULL) == -EAGAIN);
  next = collect(station, normal(3));
  CHECK(next.last.affected_slices == 4);
  CHECK(!ag_recover(&station.api, &next, &next.quarantined, NULL));
  CHECK(!transition(station, 2, 2, DRM_AIGPU_SLICE_RESUME));
  CHECK(read_value(a, BASE) == 0x1234);
  leave(a);
  leave(b);
  finish_station(station);
}

static void rearrange(void) {
  struct station station = start_station();
  struct drm_aigpu_layout layout = divide(3, 1);
  struct drm_aigpu_health before, after;
  struct drm_aigpu_health_log record;
  struct drm_aigpu_quarantine mask = {0};

  CHECK(!CALL(station.admin, LAYOUT, layout));
  before = collect(station, ecc(1, DRM_AIGPU_ECC_POISON, DRM_AIGPU_UNIT_CACHE, 1));
  CHECK(before.quarantined.cache_banks == 2);
  CHECK(before.last.affected_slices == 2);
  CHECK(!transition(station, 2, 1, DRM_AIGPU_SLICE_RESET));
  CHECK(transition(station, 2, 1, DRM_AIGPU_SLICE_RESUME) == -EIO);
  layout = divide(0, 2);
  CHECK(CALL(station.admin, LAYOUT, layout) == -EIO);
  layout = divide(3, 2);
  CHECK(CALL(station.admin, LAYOUT, layout) == -EIO);
  before = collect(station, normal(2));
  layout.slices[1].resources.cache_banks = 8;
  CHECK(!CALL(station.admin, LAYOUT, layout));
  CHECK(layout.revision == 3);
  after = health(station);
  CHECK(after.revision == 3 && after.last.revision == 2 && after.last.affected_slices == 2);
  CHECK(!memcmp(&before.last, &after.last, sizeof(after.last)));
  CHECK(ag_recover(&station.api, &before, &before.quarantined, NULL) == -ESTALE);
  CHECK(ag_recover(&station.api, &after, &mask, NULL) == -EINVAL);
  mask.reserved = 1;
  mask.cache_banks = 2;
  CHECK(ag_recover(&station.api, &after, &mask, NULL) == -EINVAL);
  mask.reserved = 0;
  mask.global = 8;
  CHECK(ag_recover(&station.api, &after, &mask, NULL) == -EINVAL);
  mask.global = 0;
  mask.cache_banks |= 1;
  CHECK(ag_recover(&station.api, &after, &mask, NULL) == -ENOENT);
  after = collect(station, normal(3));
  CHECK(!after.last.affected_slices && after.quarantined.cache_banks == 2);
  CHECK(!ag_recover(&station.api, &after, &after.quarantined, NULL));
  CHECK(!ag_health_next(&station.api, &station.limits, 1, &record));
  CHECK(!memcmp(&before.last, &record.record, sizeof(record.record)));
  layout = divide(0, 3);
  CHECK(!CALL(station.admin, LAYOUT, layout));
  finish_station(station);
}

static int read_failure(void *opaque, __u32 offset, __u32 *value) {
  (void)opaque;
  (void)offset;
  (void)value;
  return -EIO;
}

static void global(void) {
  struct station station = start_station();
  struct drm_aigpu_layout layout = divide(3, 1);
  struct drm_aigpu_sample sample = normal(1);
  struct drm_aigpu_health status;
  struct ag_sensor_reader reader = {NULL, read_failure};
  struct drm_aigpu_quarantine source = { .global = DRM_AIGPU_QUARANTINE_SOURCE };
  struct ag_event_batch events;
  struct arena a;

  CHECK(!CALL(station.admin, LAYOUT, layout));
  a = join(station, 2, 0);
  sample.temperature_mc[2] = 106500;
  status = collect(station, sample);
  CHECK(status.last.affected_slices == 7 && status.last.critical == 4);
  CHECK(context_status(a) == DRM_AIGPU_CONTEXT_LOST);
  CHECK(ag_recover(&station.api, &status, &status.quarantined, NULL) == -EAGAIN);
  sample = normal(2);
  sample.temperature_mc[2] = 81000;
  status = collect(station, sample);
  CHECK(!status.last.critical && status.last.warm == 4);
  CHECK(ag_recover(&station.api, &status, &status.quarantined, NULL) == -EAGAIN);
  sample = normal(3);
  sample.valid &= ~DRM_AIGPU_SENSOR_DIE0;
  sample.temperature_mc[0] = 0;
  status = collect(station, sample);
  CHECK(!status.last.warm);
  CHECK(ag_recover(&station.api, &status, &status.quarantined, NULL) == -EAGAIN);
  status = collect(station, normal(7));
  CHECK(status.last.gap == 3 && status.last.ticket == 4);
  CHECK(status.quarantined.global == (DRM_AIGPU_QUARANTINE_THERMAL | DRM_AIGPU_QUARANTINE_GAP));
  CHECK(ag_recover(&station.api, &status, &status.quarantined, NULL) == -EAGAIN);
  CHECK(ag_mock_health_capture(station.device, &reader) == -EIO);
  status = health(station);
  CHECK(status.quarantined.global == DRM_AIGPU_QUARANTINE_ALL && status.source_status == -EIO);
  CHECK(ag_recover(&station.api, &status, &source, NULL) == -EAGAIN);
  status = collect(station, normal(8));
  CHECK(status.quarantined.global == DRM_AIGPU_QUARANTINE_ALL && !status.source_status);
  CHECK(ag_recover(&station.api, &status, &source, NULL) == -EBUSY);
  leave(a);
  CHECK(!ag_recover(&station.api, &status, &source, NULL));
  CHECK(transition(station, 2, 0, DRM_AIGPU_SLICE_RESUME) == -EIO);
  status = health(station);
  CHECK(!(status.quarantined.global & source.global));
  CHECK(!ag_recover(&station.api, &status, &status.quarantined, NULL));
  CHECK(!ag_events_read(&station.api, 0, &events));
  CHECK(events.count >= 2 && events.records[events.count - 1].type == DRM_AIGPU_EVENT_RECOVERY);
  CHECK(events.records[events.count - 1].value == status.generation + 1);
  CHECK(!transition(station, 2, 0, DRM_AIGPU_SLICE_RESUME));
  CHECK(!transition(station, 2, 1, DRM_AIGPU_SLICE_RESUME));
  CHECK(!transition(station, 2, 2, DRM_AIGPU_SLICE_RESUME));
  finish_station(station);
}

int main(void) {
  selective();
  rearrange();
  global();
  return pass("quarantine, command containment and guarded recovery");
}

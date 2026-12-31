// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void routed(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct ag_mock_file *alice = client(device, 100, 0);
  struct ag_mock_file *bob = client(device, 101, 0);
  struct ag_endpoint first = bind_client(alice);
  struct ag_endpoint second = bind_client(bob);
  struct ag_endpoint control = bind_client(admin);
  struct ag_event_batch events;
  struct drm_aigpu_layout layout = divide(2, 1);
  struct drm_aigpu_context owned = create(2, 0, 1);
  struct drm_aigpu_slice slice;

  CHECK(ag_mock_poll(alice, 1) == -ETIMEDOUT);
  CHECK(!ag_events_read(&first, 0, &events) && !events.count);
  CHECK(!CALL(admin, LAYOUT, layout));
  CHECK(!CALL(alice, CONTEXT, owned));
  INIT(slice);
  slice.revision = 2;
  slice.operation = DRM_AIGPU_SLICE_RESET;
  CHECK(!CALL(admin, SLICE, slice));
  CHECK(!ag_events_read(&first, 0, &events));
  CHECK(!events.skipped && events.count == 4 && events.cursor == 4);
  CHECK(events.records[0].type == DRM_AIGPU_EVENT_LAYOUT && events.records[0].value == 2);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_CREATED);
  CHECK(events.records[2].type == DRM_AIGPU_EVENT_LOST && events.records[2].context == owned.handle);
  CHECK(events.records[3].type == DRM_AIGPU_EVENT_RESET && events.records[3].value == 1);
  CHECK(!ag_mock_poll(alice, 0));
  CHECK(!ag_events_ack(&first, 2));
  CHECK(!ag_mock_poll(alice, 0));
  CHECK(!ag_events_ack(&first, 4));
  CHECK(ag_mock_poll(alice, 0) == -ETIMEDOUT);
  CHECK(!ag_events_read(&first, 0, &events) && events.count == 4);
  CHECK(ag_events_ack(&first, 3) == -ESTALE);
  CHECK(ag_events_ack(&first, 5) == -EINVAL);
  CHECK(ag_events_read(&first, 5, &events) == -EINVAL);
  CHECK(!ag_events_read(&second, 0, &events) && events.count == 1);
  CHECK(events.records[0].type == DRM_AIGPU_EVENT_LAYOUT);
  CHECK(!ag_events_read(&control, 0, &events) && events.count == 2);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_RESET && !events.records[1].context);
  CHECK(!ag_release(&first, owned.handle));
  slice.operation = DRM_AIGPU_SLICE_RESUME;
  CHECK(!CALL(admin, SLICE, slice));
  CHECK(!ag_events_read(&first, 4, &events) && events.count == 2);
  CHECK(events.records[0].type == DRM_AIGPU_EVENT_DESTROYED);
  CHECK(events.records[1].type == DRM_AIGPU_EVENT_RESUMED);
  CHECK(!ag_mock_close(alice));
  CHECK(!ag_mock_close(bob));
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_destroy(device));
}

static void interrupts(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct ag_mock_file *user = client(device, 100, 0);
  struct ag_endpoint endpoint = bind_client(admin);
  struct ag_vfio_reader reader;
  struct ag_vfio_snapshot snapshot;
  struct ag_event_batch batch;
  __u8 bytes[32];

  CHECK(!ag_mock_vfio_reader(device, &reader));
  CHECK(!ag_vfio_capture(&reader, &snapshot));
  CHECK(snapshot.interrupt_limit == 4);
  CHECK(ag_mock_mask_vector(device, 1, 2) == -EINVAL);
  CHECK(ag_mock_mask_vector(device, 4, 1) == -EINVAL);
  CHECK(ag_mock_interrupt(device, 4) == -EINVAL);
  CHECK(!ag_mock_mask_vector(device, 2, 1));
  CHECK(!ag_mock_mask_vector(device, 3, 1));
  CHECK(!ag_mock_interrupt(device, 2));
  CHECK(!ag_mock_interrupt(device, 3));
  CHECK(!ag_mock_interrupt(device, 2));
  CHECK(!reader.read(device, snapshot.inventory.pending.offset, bytes, sizeof(bytes)));
  CHECK(bytes[0] == 12 && !bytes[1]);
  CHECK(!reader.read(device, snapshot.inventory.table.offset + 16, bytes, sizeof(bytes)));
  CHECK(!bytes[12] && bytes[28] == 1);
  CHECK(!reader.read(device, snapshot.inventory.table.offset + 64, bytes, sizeof(bytes)));
  CHECK(bytes[12] == 1 && bytes[28] == 1);
  CHECK(ag_mock_poll(admin, 0) == -ETIMEDOUT);
  CHECK(!ag_mock_mask_vector(device, 2, 0));
  CHECK(!ag_mock_mask_vector(device, 2, 0));
  CHECK(!reader.read(device, snapshot.inventory.pending.offset, bytes, sizeof(bytes)));
  CHECK(bytes[0] == 8);
  CHECK(!ag_mock_interrupt(device, 2));
  CHECK(!ag_mock_mask_vector(device, 3, 0));
  CHECK(!ag_mock_poll(admin, 0));
  CHECK(ag_mock_poll(user, 0) == -ETIMEDOUT);
  CHECK(!ag_events_read(&endpoint, 0, &batch) && batch.count == 3);
  CHECK(batch.records[0].type == DRM_AIGPU_EVENT_INTERRUPT && batch.records[0].value == 2);
  CHECK(batch.records[1].value == 2 && batch.records[2].value == 3);
  CHECK(!ag_mock_audit(device));
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_close(user));
  CHECK(!ag_mock_destroy(device));
}

struct event_source {
  struct ag_endpoint endpoint;
  struct ag_mock_device *device;
  unsigned int reads;
};

static int inject(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct event_source *source = opaque;
  unsigned int i;

  if (command == DRM_IOCTL_AIGPU_EVENT && ++source->reads == 2) {
    for (i = 0; i < 100; ++i) {
      CHECK(!ag_mock_interrupt(source->device, i % 4));
    }
  }
  return source->endpoint.request(source->endpoint.opaque, command, payload, bytes);
}

static void retention(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct event_source source = { bind_client(admin), device, 0 };
  struct ag_endpoint endpoint = { &source, inject };
  struct ag_event_batch batch;
  unsigned int i;

  for (i = 0; i < 100; ++i) {
    CHECK(!ag_mock_interrupt(device, i % 4));
  }
  CHECK(!ag_events_read(&source.endpoint, 0, &batch));
  CHECK(batch.count == 64 && batch.skipped == 36 && batch.cursor == 100);
  for (i = 0; i < batch.count; ++i) {
    CHECK(batch.records[i].sequence == i + 37 && batch.records[i].value == i % 4);
  }
  CHECK(!ag_events_read(&endpoint, 0, &batch));
  CHECK(batch.count == 1 && batch.skipped == 99 && batch.cursor == 100);
  CHECK(batch.records[0].sequence == 37);
  CHECK(!ag_events_ack(&endpoint, batch.cursor));
  CHECK(!ag_mock_poll(admin, 0));
  CHECK(!ag_events_read(&endpoint, batch.cursor, &batch));
  CHECK(batch.count == 64 && batch.skipped == 36 && batch.cursor == 200);
  CHECK(!ag_events_ack(&endpoint, batch.cursor));
  CHECK(ag_mock_poll(admin, 2) == -ETIMEDOUT);
  CHECK(!ag_mock_audit(device));
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_destroy(device));
}

static void removal(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 100, 0);
  struct ag_mock_file *unused = NULL;
  struct ag_endpoint endpoint = bind_client(file);
  struct drm_aigpu_context context = create(1, 0, 1);
  struct ag_snapshot snapshot;

  CHECK(!CALL(file, CONTEXT, context));
  CHECK(!ag_mock_poll(file, 0));
  CHECK(!ag_mock_unplug(device));
  CHECK(!ag_mock_unplug(device));
  CHECK(!ag_mock_audit(device));
  CHECK(ag_mock_poll(file, 1) == -ENODEV);
  CHECK(ag_snapshot_read(&endpoint, &snapshot) == -ENODEV);
  CHECK(ag_release(&endpoint, context.handle) == -ENODEV);
  CHECK(ag_mock_open(device, 0, 1, &unused) == -ENODEV && !unused);
  CHECK(ag_mock_mask_vector(device, 2, 1) == -ENODEV);
  CHECK(ag_mock_interrupt(device, 2) == -ENODEV);
  CHECK(ag_mock_destroy(device) == -EBUSY);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_audit(device));
  CHECK(!ag_mock_destroy(device));
}

int main(void) {
  routed();
  interrupts();
  retention();
  removal();
  return pass("file events, overflow, masked MSI-X vectors and unplug");
}

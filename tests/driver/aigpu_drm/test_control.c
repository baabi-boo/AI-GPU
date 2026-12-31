// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void invalid_abi(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 0, 1);
  struct ag_mock_file *unused = NULL;
  struct drm_aigpu_query query;
  struct drm_aigpu_query copy;
  unsigned char bytes[sizeof(query) + 2];
  unsigned int i;

  INIT(query);
  CHECK(!CALL(file, QUERY, query));
  CHECK(query.slices == 1 && query.layout_revision == 1);
  CHECK(query.event_depth == 64 && query.max_contexts == 32);
  CHECK(query.page_bytes == 4096 && query.link.active_vectors == 4);
  CHECK((query.capabilities & (DRM_AIGPU_CAP_MOCK | DRM_AIGPU_CAP_EVENTS | DRM_AIGPU_CAP_SLICES))
        == (DRM_AIGPU_CAP_MOCK | DRM_AIGPU_CAP_EVENTS | DRM_AIGPU_CAP_SLICES));
  memset(bytes, 0xaa, sizeof(bytes));
  INIT(copy);
  memcpy(bytes + 1, &copy, sizeof(copy));
  CHECK(!ag_mock_ioctl(file, DRM_IOCTL_AIGPU_QUERY, bytes + 1, sizeof(copy)));
  CHECK(!memcmp(bytes + 1, &query, sizeof(copy)));
  CHECK(bytes[0] == 0xaa && bytes[sizeof(bytes) - 1] == 0xaa);
  for (i = 0; i < sizeof(query); ++i) {
    CHECK(ag_mock_ioctl(file, DRM_IOCTL_AIGPU_QUERY, &copy, i) == -EINVAL);
  }
  CHECK(ag_mock_ioctl(file, DRM_IOCTL_AIGPU_QUERY, NULL, sizeof(query)) == -EINVAL);
  CHECK(ag_mock_ioctl(file, DRM_IOCTL_AIGPU_QUERY ^ (1U << _IOC_DIRSHIFT), &copy, sizeof(copy)) == -ENOTTY);
  CHECK(ag_mock_ioctl(file, DRM_IOCTL_AIGPU_QUERY ^ (1U << _IOC_SIZESHIFT), &copy, sizeof(copy)) == -ENOTTY);
  CHECK(ag_mock_ioctl(file, 0, &copy, sizeof(copy)) == -ENOTTY);
  copy.header.version++;
  CHECK(CALL(file, QUERY, copy) == -EPROTONOSUPPORT);
  INIT(copy);
  copy.header.size--;
  CHECK(CALL(file, QUERY, copy) == -EINVAL);
  INIT(copy);
  copy.header.flags = 1;
  CHECK(CALL(file, QUERY, copy) == -EINVAL);
  INIT(copy);
  copy.header.reserved = 1;
  CHECK(CALL(file, QUERY, copy) == -EINVAL);
  CHECK(!copy.layout_revision);
  CHECK(ag_mock_open(device, DRM_AIGPU_PUBLIC, 0, &unused) == -EINVAL && !unused);
  CHECK(ag_mock_open(device, 100, 2, &unused) == -EINVAL && !unused);
  CHECK(ag_mock_destroy(device) == -EBUSY);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));
}

static void layout_errors(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct ag_mock_file *user = client(device, 100, 0);
  struct drm_aigpu_layout proposal = divide(8, 1);
  struct drm_aigpu_layout invalid;
  struct ag_endpoint endpoint = bind_client(user);
  struct ag_snapshot snapshot;

  CHECK(CALL(user, LAYOUT, proposal) == -EPERM);
  invalid = proposal;
  invalid.count = 9;
  CHECK(CALL(admin, LAYOUT, invalid) == -EINVAL);
  invalid.count = 7;
  CHECK(CALL(admin, LAYOUT, invalid) == -EINVAL);
  invalid = proposal;
  invalid.slices[0].reserved = 1;
  CHECK(CALL(admin, LAYOUT, invalid) == -EINVAL);
  invalid = proposal;
  invalid.slices[7].resources.clusters = 0;
  CHECK(CALL(admin, LAYOUT, invalid) == -EINVAL);
  invalid.slices[7].resources.clusters = 1;
  CHECK(CALL(admin, LAYOUT, invalid) == -ENOSPC);
  invalid.slices[7].resources.clusters = 2;
  CHECK(CALL(admin, LAYOUT, invalid) == -ENOSPC);
  invalid = proposal;
  invalid.slices[0].resources.queues = UINT64_MAX;
  CHECK(CALL(admin, LAYOUT, invalid) == -ENOSPC);
  invalid = proposal;
  invalid.slices[0].resources.system_bytes += 4096;
  CHECK(CALL(admin, LAYOUT, invalid) == -ENOSPC);
  invalid = divide(1, 1);
  invalid.slices[0].resources.local_bytes += 4096;
  CHECK(CALL(admin, LAYOUT, invalid) == -ENOSPC);
  invalid = divide(1, 1);
  invalid.slices[0].resources.local_bytes--;
  CHECK(CALL(admin, LAYOUT, invalid) == -EINVAL);

  CHECK(!ag_snapshot_read(&endpoint, &snapshot));
  CHECK(snapshot.visible == 1 && snapshot.device.layout_revision == 1);
  CHECK(snapshot.slices[0].spec.owner_uid == DRM_AIGPU_PUBLIC);
  CHECK(ag_mock_poll(user, 0) == -ETIMEDOUT);
  CHECK(!CALL(admin, LAYOUT, proposal));
  CHECK(proposal.revision == 2);
  CHECK(!ag_snapshot_read(&endpoint, &snapshot));
  CHECK(snapshot.visible == 1 && snapshot.device.slices == 8);
  CHECK(snapshot.slices[0].spec.owner_uid == 100 && !snapshot.slices[1].revision);
  invalid = divide(0, 1);
  CHECK(CALL(admin, LAYOUT, invalid) == -ESTALE);
  invalid.revision = 2;
  CHECK(!CALL(admin, LAYOUT, invalid));
  CHECK(!ag_snapshot_read(&endpoint, &snapshot));
  CHECK(snapshot.device.layout_revision == 3 && snapshot.device.slices == 1);
  CHECK(snapshot.slices[0].spec.owner_uid == DRM_AIGPU_PUBLIC);
  CHECK(!ag_mock_audit(device));
  CHECK(!ag_mock_close(user));
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_destroy(device));
}

static void isolation(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *admin = client(device, 0, 1);
  struct ag_mock_file *alice = client(device, 100, 0);
  struct ag_mock_file *other = client(device, 100, 0);
  struct ag_mock_file *bob = client(device, 101, 0);
  struct drm_aigpu_layout layout = divide(2, 1);
  struct drm_aigpu_context a = create(2, 0, 5);
  struct drm_aigpu_context b = create(2, 1, 1U << 13);
  struct drm_aigpu_context c;
  struct drm_aigpu_slice slice;

  CHECK(!CALL(admin, LAYOUT, layout));
  CHECK(CALL(alice, CONTEXT, b) == -EACCES);
  CHECK(!CALL(bob, CONTEXT, b) && b.state == DRM_AIGPU_CONTEXT_READY);
  CHECK(CALL(bob, CONTEXT, a) == -EACCES);
  CHECK(!CALL(alice, CONTEXT, a) && a.handle > b.handle);
  CHECK(CALL(alice, CONTEXT, a) == -EINVAL);
  a.operation = DRM_AIGPU_CONTEXT_GET;
  CHECK(CALL(other, CONTEXT, a) == -ENOENT);
  CHECK(CALL(admin, CONTEXT, a) == -ENOENT);
  CHECK(!CALL(alice, CONTEXT, a));
  c = create(2, 0, 4);
  CHECK(CALL(other, CONTEXT, c) == -ENOSPC);
  c = create(1, 0, 2);
  CHECK(CALL(alice, CONTEXT, c) == -ESTALE);
  c = create(2, 0, 8);
  c.reservation.system_bytes = 1ULL << 29;
  CHECK(CALL(alice, CONTEXT, c) == -ENOSPC);
  c.reservation.system_bytes -= 4096;
  CHECK(!CALL(alice, CONTEXT, c));
  CHECK(CALL(admin, LAYOUT, layout) == -EBUSY);
  INIT(slice);
  slice.revision = 2;
  CHECK(!CALL(alice, SLICE, slice));
  CHECK(slice.contexts == 2 && slice.used.queues == 13 && slice.used.local_bytes == 8192);
  CHECK(slice.used.system_bytes == (1ULL << 29));
  CHECK(CALL(bob, SLICE, slice) == -EACCES);
  slice.operation = DRM_AIGPU_SLICE_DRAIN;
  CHECK(CALL(alice, SLICE, slice) == -EPERM);
  CHECK(!CALL(admin, SLICE, slice) && slice.state == DRM_AIGPU_SLICE_DRAINING);
  CHECK(CALL(admin, SLICE, slice) == -EALREADY);
  slice.operation = DRM_AIGPU_SLICE_RESUME;
  CHECK(CALL(admin, SLICE, slice) == -EBUSY);
  CHECK(!CALL(alice, CONTEXT, a) && a.state == DRM_AIGPU_CONTEXT_READY);
  c = create(2, 0, 32);
  CHECK(CALL(alice, CONTEXT, c) == -EBUSY);
  CHECK(!ag_mock_close(alice));
  CHECK(!ag_mock_audit(device));
  slice.operation = DRM_AIGPU_SLICE_GET;
  CHECK(!CALL(other, SLICE, slice) && slice.state == DRM_AIGPU_SLICE_STOPPED);
  CHECK(!slice.contexts && !slice.used.queues && !slice.used.local_bytes && !slice.used.system_bytes);
  slice.operation = DRM_AIGPU_SLICE_RESUME;
  CHECK(!CALL(admin, SLICE, slice) && slice.state == DRM_AIGPU_SLICE_ACTIVE);
  CHECK(!CALL(other, CONTEXT, c));
  slice.operation = DRM_AIGPU_SLICE_RESET;
  CHECK(!CALL(admin, SLICE, slice) && slice.state == DRM_AIGPU_SLICE_FAULTED);
  CHECK(slice.resets == 1 && slice.contexts == 1 && slice.used.queues == 32);
  CHECK(!ag_mock_audit(device));
  slice.operation = DRM_AIGPU_SLICE_RESUME;
  CHECK(CALL(admin, SLICE, slice) == -EBUSY);
  c.operation = DRM_AIGPU_CONTEXT_GET;
  b.operation = DRM_AIGPU_CONTEXT_GET;
  CHECK(!CALL(other, CONTEXT, c) && c.state == DRM_AIGPU_CONTEXT_LOST);
  CHECK(!CALL(bob, CONTEXT, b) && b.state == DRM_AIGPU_CONTEXT_READY);
  c.operation = DRM_AIGPU_CONTEXT_DESTROY;
  CHECK(!CALL(other, CONTEXT, c));
  CHECK(CALL(other, CONTEXT, c) == -ENOENT);
  CHECK(!CALL(admin, SLICE, slice) && slice.state == DRM_AIGPU_SLICE_ACTIVE);
  CHECK(!ag_mock_audit(device));
  CHECK(!ag_mock_close(bob));
  CHECK(!ag_mock_close(other));
  CHECK(!ag_mock_close(admin));
  CHECK(!ag_mock_destroy(device));
}

static void quotas(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 1, 0);
  struct ag_endpoint endpoint = bind_client(file);
  struct ag_placement request = { .queue_count = 1, .local_bytes = 4096, .slice = AG_ANY_SLICE };
  struct drm_aigpu_context entries[DRM_AIGPU_MAX_CONTEXTS];
  struct drm_aigpu_context extra;
  unsigned int i;

  for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
    CHECK(!ag_acquire(&endpoint, &request, &entries[i]));
    CHECK(entries[i].reservation.queues == (1ULL << i));
    CHECK(!ag_mock_audit(device));
  }
  CHECK(ag_acquire(&endpoint, &request, &extra) == -EMFILE);
  CHECK(!ag_release(&endpoint, entries[1].handle));
  CHECK(!ag_acquire(&endpoint, &request, &extra));
  CHECK(extra.handle > entries[DRM_AIGPU_MAX_CONTEXTS - 1].handle && extra.reservation.queues == 2);
  CHECK(ag_release(&endpoint, entries[1].handle) == -ENOENT);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_audit(device));
  file = client(device, 1, 0);
  endpoint = bind_client(file);
  request.queue_count = 64;
  request.minimum_queues = 1ULL << 63;
  CHECK(!ag_acquire(&endpoint, &request, &extra));
  CHECK(extra.reservation.queues == UINT64_MAX);
  CHECK(ag_acquire(&endpoint, &request, &extra) == -ENOSPC);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));
}

/* Exhaustively compare best-fit selection against independent subset
 * enumeration over two partitions with three lanes each. */
static void enumeration(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 0, 1);
  struct ag_endpoint endpoint = bind_client(file);
  struct drm_aigpu_layout layout = divide(2, 1);
  struct ag_snapshot inventory;
  struct ag_placement request = { .system_bytes = 4096, .slice = AG_ANY_SLICE };
  unsigned int occupied, must, need;

  layout.slices[0].resources.queues = 7;
  layout.slices[1].resources.queues = 56;
  CHECK(!CALL(file, LAYOUT, layout));
  CHECK(!ag_snapshot_read(&endpoint, &inventory));
  for (occupied = 0; occupied < 64; ++occupied) {
    inventory.slices[0].used.queues = occupied & 7;
    inventory.slices[1].used.queues = occupied & 56;
    for (must = 0; must < 64; ++must) {
      for (need = 1; need <= 3; ++need) {
        struct drm_aigpu_context candidate;
        unsigned int expected = 0, pick = 0, lowest = 4;
        unsigned int mask;
        int rc;

        request.minimum_queues = must;
        request.queue_count = need;
        rc = ag_place(&inventory, &request, &candidate);
        if ((unsigned int)__builtin_popcount(must) > need) {
          CHECK(rc == -EINVAL);
          continue;
        }
        for (mask = 1; mask < 64; ++mask) {
          unsigned int domain = mask < 8 ? 7 : 56;
          unsigned int available = __builtin_popcount(domain & ~occupied);
          if ((unsigned int)__builtin_popcount(mask) == need && !(mask & occupied)
              && (mask & must) == must && (mask & domain) == mask && available < lowest) {
            lowest = available;
            pick = domain == 7 ? 0 : 1;
            expected = mask;
          }
        }
        CHECK(rc == (expected ? 0 : -ENOSPC));
        if (expected) {
          CHECK(candidate.slice == pick && candidate.reservation.queues == expected);
        }
      }
    }
  }
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));
}

int main(void) {
  invalid_abi();
  layout_errors();
  isolation();
  quotas();
  enumeration();
  return pass("version, ownership, reservations, slice control and placement");
}

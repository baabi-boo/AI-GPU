// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void layout(void) {
  aigpuDrmBoard device = board(NULL);
  CHECK(aigpuDrmApiVersion() == AIGPU_DRM_API_VERSION);
  aigpuObjectType type;
  OK(aigpuHandleType(device, &type));
  CHECK(type == AIGPU_TYPE_DRM_BOARD);
  aigpuDrmFile admin, user;
  INVALID(aigpuDrmBoardOpen(device, 9, 2, &admin));
  OK(aigpuDrmBoardOpen(device, 7, 1, &admin));
  OK(aigpuDrmBoardOpen(device, 9, 0, &user));
  struct ag_snapshot snapshot;
  OK(aigpuDrmFileSnapshot(user, &snapshot));
  CHECK(snapshot.visible == 1 && snapshot.device.layout_revision == 1);
  CHECK(snapshot.device.capabilities & DRM_AIGPU_CAP_MOCK);
  struct drm_aigpu_slice_spec layout[] = {
    {{1, 1, 1, 0x55, 1ULL << 27, 1ULL << 26}, 11, 0},
    {{4, 2, 2, 0xf00, 1ULL << 27, 1ULL << 26}, 9, 0}
  };
  uint64_t revision = 99;
  EXPECT(AIGPU_ACCESS_DENIED, aigpuDrmFileConfigure(user, 1, 2, layout, &revision));
  CHECK(aigpuDrmLastFailure()->driver_errno == -EPERM && revision == 99);
  INVALID(aigpuDrmFileConfigure(admin, 1, 2, layout, NULL));
  CHECK(!aigpuDrmLastFailure()->driver_errno);
  RANGE(aigpuDrmFileConfigure(admin, 1, SIZE_MAX, layout, &revision));
  INVALID(aigpuDrmFileConfigure(admin, 1, 1, NULL, &revision));
  OK(aigpuDrmFileConfigure(admin, 1, 2, layout, &revision));
  CHECK(revision == 2);
  OK(aigpuDrmFileSnapshot(user, &snapshot));
  CHECK(snapshot.visible == 2);
  struct ag_placement placement = request(2, PAGE, PAGE);
  aigpuDrmLease lease;
  INVALID(aigpuDrmLeaseCreate(user, &placement, UINT32_MAX, &lease));
  OK(aigpuDrmLeaseCreate(user, &placement, AIGPU_DRM_FAULT_MANUAL, &lease));
  struct drm_aigpu_context context;
  OK(aigpuDrmLeaseInfo(lease, &context));
  CHECK(context.slice == 1 && context.reservation.queues == 0x300);
  struct drm_aigpu_slice state;
  INVALID(aigpuDrmFileControl(admin, 2, 1, 3, &state));
  OK(aigpuDrmFileControl(admin, 2, 1, AIGPU_DRM_DRAIN, &state));
  CHECK(state.state == DRM_AIGPU_SLICE_DRAINING);
  DROP(lease);
  OK(aigpuDrmFileControl(admin, 2, 1, AIGPU_DRM_RESUME, &state));
  struct ag_event_batch events;
  OK(aigpuDrmFileEvents(user, 0, &events));
  CHECK(events.count && !events.skipped);
  OK(aigpuDrmFileAcknowledge(user, events.cursor));
  OK(aigpuDrmFileEvents(user, events.cursor, &events));
  CHECK(!events.count);
  aigpuDrmCleanup stats;
  OK(aigpuDrmFileCleanup(user, &stats));
  CHECK(stats.leases == 1 && !stats.errors);
  OK(aigpuDrmFileConfigure(admin, 2, 0, NULL, &revision));
  OK(aigpuDrmBoardAudit(device));
  OK(aigpuDrmBoardUnplug(device));
  EXPECT(AIGPU_CLOSED, aigpuDrmFileSnapshot(user, &snapshot));
  CHECK(aigpuDrmLastFailure()->driver_errno == -ENODEV);
  EXPECT(AIGPU_INVALID_HANDLE, aigpuDrmBoardAudit(admin));
  DROP(admin);
  DROP(user);
  DROP(device);
}

static void recovery(void) {
  struct drm_aigpu_limits limits = {
    .sensors = DRM_AIGPU_SENSOR_POWER, .features = DRM_AIGPU_HEALTH_ECC,
    .power_limit_uw = 300000000, .power_hysteresis_uw = 10000000
  };
  aigpuDrmBoard device = board(&limits);
  aigpuDrmFile admin;
  OK(aigpuDrmBoardOpen(device, 12, 1, &admin));
  struct drm_aigpu_sample spike = {
    .sequence = 1, .timestamp_ns = 100000, .valid = DRM_AIGPU_SENSOR_POWER,
    .power_uw = 400000000, .ecc = DRM_AIGPU_ECC_UNCORRECTABLE,
    .unit = DRM_AIGPU_UNIT_CHANNEL, .count = 1, .syndrome = 0x123
  };
  OK(aigpuDrmBoardPublish(device, &spike));
  struct drm_aigpu_health health;
  OK(aigpuDrmFileHealth(admin, &health));
  CHECK(health.quarantined.channels == 1);
  uint64_t generation;
  BUSY(aigpuDrmFileRecover(admin, &health, &health.quarantined, &generation));
  struct drm_aigpu_sample clear = {
    .sequence = 2, .timestamp_ns = 200000, .valid = DRM_AIGPU_SENSOR_POWER, .power_uw = 200000000
  };
  OK(aigpuDrmBoardPublish(device, &clear));
  BUSY(aigpuDrmFileRecover(admin, &health, &health.quarantined, &generation));
  OK(aigpuDrmFileHealth(admin, &health));
  OK(aigpuDrmFileRecover(admin, &health, &health.quarantined, &generation));
  CHECK(generation == health.generation + 1);
  OK(aigpuDrmBoardAudit(device));
  DROP(admin);
  DROP(device);
}

int main(void) {
  layout();
  recovery();
  puts("runtime_b2 DRM C board, health recovery and administrative ownership: PASS");
  return 0;
}

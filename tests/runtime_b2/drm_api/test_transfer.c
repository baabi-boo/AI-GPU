// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void mapping(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion root = storage(lease, PAGE + 121, LOCAL);
  uint32_t owns;
  OK(aigpuDrmLeaseOwns(lease, root, &owns));
  CHECK(owns);
  aigpuDrmWindow window;
  OK(aigpuDrmWindowInit(&window));
  window.high = 1;
  window.before = 2 * PAGE;
  window.after = PAGE;
  aigpuDrmRegion view;
  INVALID(aigpuDrmRegionMap(root, AIGPU_WRITE, &window, &view));
  OK(aigpuDrmRegionMap(root, AIGPU_READ_WRITE, &window, &view));
  aigpuDrmView direct = info(root);
  aigpuDrmView indirect = info(view);
  CHECK(!direct.address && indirect.address == window.end - 3 * PAGE);
  CHECK(direct.bytes == PAGE + 121 && direct.object.bytes == 2 * PAGE);
  CHECK(direct.object.handle == indirect.object.handle);
  struct ag_vm_snapshot mappings;
  struct drm_aigpu_memory memory;
  OK(aigpuDrmLeaseMappings(lease, &mappings));
  OK(aigpuDrmLeaseMemory(lease, &memory));
  CHECK(memory.local_bytes == 2 * PAGE && memory.virtual_bytes == 2 * PAGE);
  CHECK(memory.revision == mappings.memory.revision);
  const size_t n = 333;
  aigpuDrmRegion part = slice(view, 33, n);
  uint32_t relation;
  OK(aigpuDrmRegionRelation(part, root, &relation));
  CHECK(relation == (AIGPU_DRM_OVERLAPS | AIGPU_DRM_CONTAINED));
  CHECK(info(part).address == indirect.address + 33 && info(part).offset == 33);
  uint8_t data[333], actual[333];
  random_bytes(data, n, 11077);
  OK(aigpuDrmRegionWrite(part, data, n, direct.object.version));
  BUSY(aigpuDrmRegionWrite(part, data, n, direct.object.version));
  memset(actual, 0x61, n);
  BUSY(aigpuDrmRegionRead(part, actual, n, direct.object.version));
  CHECK(actual[0] == 0x61 && actual[n-1] == 0x61);
  OK(aigpuDrmRegionRead(part, actual, n, 0));
  CHECK(!memcmp(data, actual, n));
  INVALID(aigpuDrmRegionRead(part, actual, 0, 0));
  INVALID(aigpuDrmRegionInspect(part, actual, n - 1, 0));
  INVALID(aigpuDrmRegionProtect(part, AIGPU_READ));
  OK(aigpuDrmRegionProtect(view, AIGPU_READ));
  CHECK(info(part).mode == AIGPU_READ);
  EXPECT(AIGPU_ACCESS_DENIED, aigpuDrmRegionWrite(part, data, n, 0));
  OK(aigpuDrmRegionSeal(root));
  EXPECT(AIGPU_ACCESS_DENIED, aigpuDrmRegionProtect(view, AIGPU_READ_WRITE));
  DROP(root);
  DROP(lease);
  DROP(view);
  OK(aigpuDrmRegionInspect(part, actual, n, 0));
  CHECK(!memcmp(data, actual, n));
  DROP(part);
}

static void faults(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion region = storage(lease, PAGE + 16, MANAGED);
  struct drm_aigpu_fault fault;
  OK(aigpuDrmLeaseFault(lease, &fault));
  CHECK(!fault.ticket);
  uint8_t byte = 7;
  BUSY(aigpuDrmRegionFill(region, &byte, 1, 0));
  CHECK(aigpuDrmLastFailure()->driver_errno == -EAGAIN);
  OK(aigpuDrmLeaseFault(lease, &fault));
  CHECK(fault.ticket);
  INVALID(aigpuDrmLeaseResolve(lease, &fault, MANAGED));
  OK(aigpuDrmLeaseResolve(lease, &fault, SYSTEM));
  BUSY(aigpuDrmRegionFill(region, &byte, 1, 0));
  OK(aigpuDrmLeaseFault(lease, &fault));
  OK(aigpuDrmLeaseCancel(lease, &fault));
  OK(aigpuDrmRegionPrefetch(region, LOCAL));
  fill(region, byte);
  expect_bytes(region, byte);
  OK(aigpuDrmRegionDiscard(region, info(region).object.version));
  uint32_t policy;
  INVALID(aigpuDrmLeaseSetPolicy(lease, UINT32_MAX));
  OK(aigpuDrmLeaseSetPolicy(lease, AIGPU_DRM_FAULT_PREFER_LOCAL));
  OK(aigpuDrmLeasePolicy(lease, &policy));
  CHECK(policy == AIGPU_DRM_FAULT_PREFER_LOCAL);
  uint8_t bytes[PAGE + 16];
  OK(aigpuDrmRegionRead(region, bytes, sizeof(bytes), 0));
  for (size_t i = 0; i < sizeof(bytes); ++i) {
    CHECK(!bytes[i]);
  }
  aigpuDrmStatistics stats;
  OK(aigpuDrmLeaseStatistics(lease, &stats));
  CHECK(stats.host_read_bytes == sizeof(bytes) && stats.resolved_local == 2);
  DROP(region);
  DROP(lease);
}

int main(void) {
  mapping();
  faults();
  puts("runtime_b2 DRM C alias lifetimes, stale versions and demand faults: PASS");
  return 0;
}

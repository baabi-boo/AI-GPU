// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include <aigpu/partition.h>

static void type_of(aigpuHandle object, aigpuObjectType expected) {
  aigpuObjectType type;
  OK(aigpuHandleType(object, &type));
  CHECK(type == expected);
}

static aigpuFabric fabric(void) {
  const aigpuFabricDevice devices[] = {
      {5, 0, {15, 15, 5, 15}, 4096, 128},
      {5, 1, {15, 15, 5, 15}, 4096, 128}};
  const aigpuRoute routes[] = {{0, 1, 4, 512}, {1, 0, 1, 128}};
  aigpuTenant tenant = {.id = 32};
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuBudgetUnlimited(NULL));
  OK(aigpuBudgetUnlimited(&tenant.limit));
  CHECK(tenant.limit.queue_slots == SIZE_MAX && tenant.limit.dependencies == SIZE_MAX);
  tenant.limit.contexts = 2;
  aigpuFabricOptions options = {sizeof(options), COUNT(devices), devices, 1, &tenant,
                                COUNT(routes), routes};
  aigpuFabric handle = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricCreateHost(NULL, &handle));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricCreateHost(&options, NULL));
  options.device_count = SIZE_MAX;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuFabricCreateHost(&options, &handle));
  options.device_count = COUNT(devices);
  options.tenants = NULL;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricCreateHost(&options, &handle));
  options.tenants = &tenant;
  options.route_count = 5;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuFabricCreateHost(&options, &handle));
  options.route_count = COUNT(routes);
  CHECK(!handle);
  OK(aigpuFabricCreateHost(&options, &handle));
  type_of(handle, AIGPU_TYPE_FABRIC);
  return handle;
}

static void prepare(aigpuFabric control, aigpuSlice* first, aigpuSlice* second) {
  aigpuSliceRequest requests[2];
  OK(aigpuSliceRequestInit(&requests[0]));
  CHECK(requests[0].device == AIGPU_ANY_DEVICE);
  CHECK(requests[0].execution.struct_size == sizeof(aigpuContextOptions));
  requests[0].execution.memory_limit = 4096;
  requests[0].execution.slab_size = 256;
  requests[0].execution.staging_limit = 4096;
  requests[0].bandwidth_units = 12;
  requests[1] = requests[0];
  requests[1].device = 1;
  requests[1].exact.clusters = 8;
  aigpuSlicePolicy policy;
  OK(aigpuSlicePolicyInit(&policy));
  policy.affinity = AIGPU_AFFINITY_DISTINCT_DEVICES;
  policy.placement = AIGPU_SLICE_SPREAD;
  policy.mutual_peers = 1;
  aigpuProposal plan = 0;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuFabricPreview(control, 32, SIZE_MAX, requests, &policy, &plan));
  EXPECT(AIGPU_ACCESS_DENIED, aigpuFabricPreview(control, 33, 2, requests, NULL, &plan));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricPreview(control, 32, 2, NULL, NULL, &plan));
  policy.mutual_peers = 2;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricPreview(control, 32, 2, requests, &policy, &plan));
  policy.mutual_peers = 1;
  requests[1].execution.struct_size--;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricPreview(control, 32, 2, requests, &policy, &plan));
  requests[1].execution.struct_size++;
  CHECK(!plan);
  OK(aigpuFabricPreview(control, 32, 2, requests, &policy, &plan));
  type_of(plan, AIGPU_TYPE_PROPOSAL);
  aigpuProposalInfo preview;
  OK(aigpuProposalGetInfo(plan, &preview));
  CHECK(preview.count == 2 && preview.searched == 2 && preview.tenant == 32 && preview.revision);
  aigpuAssignment assignment;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuProposalAssignment(plan, 2, &assignment));
  OK(aigpuProposalAssignment(plan, 1, &assignment));
  CHECK(assignment.device == 1 && assignment.masks.clusters == 8);
  CHECK(assignment.execution.workers == 2 && assignment.execution.memory_limit == 4096);
  CHECK(assignment.charge.staging_bytes == 8192 && assignment.charge.contexts == 1);
  policy.expected_revision = preview.revision;
  aigpuSliceGroup group = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricProvision(control, 32, 2, requests, &policy, NULL));
  OK(aigpuFabricProvision(control, 32, 2, requests, &policy, &group));
  type_of(group, AIGPU_TYPE_SLICE_GROUP);
  aigpuSliceGroup stale = 0;
  EXPECT(AIGPU_BUSY, aigpuFabricProvision(control, 32, 2, requests, &policy, &stale));
  EXPECT(AIGPU_ACCESS_DENIED, aigpuFabricProvision(control, 32, 1, requests, NULL, &stale));
  size_t count;
  OK(aigpuSliceGroupCount(group, &count));
  CHECK(count == 2 && !stale);
  EXPECT(AIGPU_INVALID_HANDLE, aigpuSliceGroupGet(plan, 0, first));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuSliceGroupGet(group, 2, first));
  OK(aigpuSliceGroupGet(group, 0, first));
  OK(aigpuSliceGroupGet(group, 1, second));
  DROP(group);
  DROP(plan);
  type_of(*first, AIGPU_TYPE_SLICE);
  type_of(*second, AIGPU_TYPE_SLICE);
}

static void transfer(aigpuFabric control, aigpuSlice first, aigpuContext a,
                     aigpuSlice second, aigpuContext b, aigpuBuffer out) {
  aigpuStream from = stream(a);
  aigpuStream to = stream(b);
  aigpuBuffer in = allocate(a, 32);
  aigpuPeer peer;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricConnect(control, first, first, &peer));
  OK(aigpuFabricConnect(control, first, second, &peer));
  type_of(peer, AIGPU_TYPE_PEER);
  uint32_t revoked;
  OK(aigpuPeerRevoked(peer, &revoked));
  CHECK(!revoked);
  aigpuTicket producer;
  aigpuTicket consumer;
  OK(aigpuStreamFill(from, in, 98, &producer));
  OK(aigpuStreamFill(to, out, 27, &consumer));
  aigpuPeerWaits waits = {1, &producer, 1, &consumer};
  aigpuExchange edge = {123, 456};
  EXPECT(AIGPU_WRONG_CONTEXT, aigpuPeerCopy(peer, from, out, to, in, &waits, &edge));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuPeerFence(peer, from, to, &waits, NULL));
  waits.destination = &producer;
  EXPECT(AIGPU_WRONG_CONTEXT, aigpuPeerFence(peer, from, to, &waits, &edge));
  waits.destination = &consumer;
  CHECK(edge.producer == 123 && edge.consumer == 456);
  OK(aigpuPeerCopy(peer, from, in, to, out, &waits, &edge));
  complete(producer);
  complete(consumer);
  complete(edge.consumer);
  complete(edge.producer);
  unsigned char data[32];
  readback(to, out, data, sizeof(data));
  for (size_t i = 0; i < sizeof(data); ++i) {
    CHECK(data[i] == 98);
  }
  OK(aigpuPeerFence(peer, from, to, NULL, &edge));
  OK(aigpuPeerRevoke(peer));
  OK(aigpuPeerRevoked(peer, &revoked));
  CHECK(revoked);
  EXPECT(AIGPU_ACCESS_DENIED, aigpuPeerFence(peer, from, to, NULL, &edge));
  complete(edge.producer);
  complete(edge.consumer);
  aigpuRouteStatus route;
  OK(aigpuPeerRoute(peer, &route));
  CHECK(route.delivered == 2 && route.delivered_bytes == 32 && route.submitted == 2);
  CHECK(!route.in_flight && !route.discarded && route.peak_staged_bytes == 32);
  DROP(peer);
  DROP(in);
  DROP(to);
  DROP(from);
}

static void incident(aigpuFabric control, aigpuSlice first, aigpuSlice second, aigpuBuffer live) {
  aigpuSliceInfo active;
  OK(aigpuSliceGetInfo(second, &active));
  CHECK(active.phase == AIGPU_SLICE_ACTIVE && active.pool.live_bytes == 32);
  aigpuIncident event = 0;
  const aigpuMasks masks = {.clusters = 8};
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricQuarantine(control, 1, &masks, 4, NULL));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuFabricQuarantine(control, 1, NULL, 4, &event));
  OK(aigpuFabricQuarantine(control, 1, &masks, 4, &event));
  type_of(event, AIGPU_TYPE_INCIDENT);
  aigpuIncidentInfo info;
  OK(aigpuIncidentGetInfo(event, &info));
  CHECK(info.id && info.affected == 1 && info.device == 1 && info.reason == 4);
  uint64_t id;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuIncidentContext(event, 1, &id));
  OK(aigpuIncidentContext(event, 0, &id));
  CHECK(id == active.context_id);
  DROP(event);
  EXPECT(AIGPU_BUSY, aigpuFabricRecover(control, info.id));
  aigpuInventory snapshot;
  OK(aigpuFabricInventory(control, &snapshot));
  type_of(snapshot, AIGPU_TYPE_INVENTORY);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuSliceClose(first, 2));
  OK(aigpuSliceClose(first, 0));
  DROP(live);
  OK(aigpuFabricRecover(control, info.id));
  EXPECT(AIGPU_INVALID_HANDLE, aigpuFabricRecover(control, info.id));
  aigpuInventory fresh;
  OK(aigpuFabricInventory(control, &fresh));
  aigpuInventoryInfo now;
  OK(aigpuInventoryGetInfo(fresh, &now));
  CHECK(!now.slices && !now.incidents);
  DROP(fresh);
  aigpuInventoryInfo before;
  OK(aigpuInventoryGetInfo(snapshot, &before));
  CHECK(before.slices == 2 && before.incidents == 1 && before.tenants == 1);
  CHECK(before.devices == 2 && before.routes == 2 && before.revision < now.revision);
  aigpuDeviceStatus device;
  OK(aigpuInventoryDevice(snapshot, 1, &device));
  CHECK(device.quarantined.clusters == 8 && device.available.clusters == 7);
  CHECK(device.available_bandwidth == 116 && device.device.die == 1);
  aigpuTenantStatus tenant;
  OK(aigpuInventoryTenant(snapshot, 0, &tenant));
  CHECK(tenant.tenant.id == 32 && tenant.used.contexts == 2 && tenant.used.bandwidth_units == 24);
  aigpuRouteStatus route;
  OK(aigpuInventoryRoute(snapshot, 0, &route));
  CHECK(route.route.source == 0 && route.route.destination == 1 && route.delivered == 2);
  aigpuSliceInfo previous;
  OK(aigpuInventorySlice(snapshot, 1, &previous));
  CHECK(previous.phase == AIGPU_SLICE_RETAINED && previous.reason == AIGPU_STOP_QUARANTINE);
  CHECK(previous.incident == info.id && previous.pool.reserved_bytes == 256);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuInventoryIncident(snapshot, 1, &event));
  OK(aigpuInventoryIncident(snapshot, 0, &event));
  DROP(snapshot);
  OK(aigpuIncidentContext(event, 0, &id));
  CHECK(id == active.context_id);
  DROP(event);
}

int main(void) {
  aigpuFabric control = fabric();
  aigpuSlice first, second;
  prepare(control, &first, &second);
  aigpuContext a, b, alias;
  OK(aigpuSliceContext(first, &a));
  OK(aigpuSliceContext(second, &b));
  OK(aigpuSliceContext(first, &alias));
  uint64_t id, repeated;
  OK(aigpuContextId(a, &id));
  OK(aigpuContextId(alias, &repeated));
  CHECK(a != alias && id == repeated);
  DROP(alias);
  aigpuBuffer output = allocate(b, 32);
  transfer(control, first, a, second, b, output);
  incident(control, first, second, output);
  DROP(control);
  EXPECT(AIGPU_CLOSED, aigpuSliceContext(first, &alias));
  EXPECT(AIGPU_CLOSED, aigpuBufferAllocate(b, 1, &output));
  DROP(first);
  DROP(second);
  DROP(a);
  DROP(b);
  puts("C17 logical partitions, shared context lifetime and peer routing: PASS");
  return 0;
}

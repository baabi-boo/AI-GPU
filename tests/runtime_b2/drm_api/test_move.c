// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void linear(void) {
  aigpuDrmLease lease = reserve_memory(AIGPU_DRM_FAULT_MANUAL, 0, 3 * PAGE);
  struct drm_aigpu_service_policy policy = {.flags = DRM_AIGPU_SERVICE_EVICT};
  OK(aigpuDrmCacheEnable(lease, &policy));
  uint8_t bytes[9 * PAGE + 33];
  uint8_t actual[sizeof(bytes)];
  const size_t skip = 137;
  const size_t length = sizeof(bytes) - skip;
  random_bytes(bytes, sizeof(bytes), 317);
  aigpuDrmRegion object = mapped(lease, sizeof(bytes), MANAGED);
  OK(aigpuDrmRegionWrite(object, bytes, sizeof(bytes), 0));
  aigpuDrmRegion src = slice(object, 0, length);
  aigpuDrmRegion dst = slice(object, skip, length);
  aigpuDrmInstruction operation = {.operation = AIGPU_DRM_COPY, .source = src, .destination = dst};
  aigpuDrmPacketLimits limits = {2, 700, 1024};
  aigpuDrmMove move;
  OK(aigpuDrmMoveCreate(&operation, &limits, &move));
  aigpuDrmMoveCost cost;
  OK(aigpuDrmMoveGet(move, &cost));
  CHECK(cost.reverse && cost.commands > 32 && cost.peak_pages == 2);
  CHECK(cost.copies == cost.commands && cost.payload_bytes == length);
  size_t extent = length;
  for (uint32_t i = 0; i < cost.commands; ++i) {
    aigpuDrmPacket packet;
    OK(aigpuDrmMovePacket(move, i, &packet));
    CHECK(!packet.signal && packet.pages <= 2 && packet.bytes <= limits.bytes);
    CHECK(packet.destination_offset + packet.bytes == extent);
    CHECK(packet.destination_offset == packet.source_offset);
    extent -= packet.bytes;
  }
  CHECK(!extent);
  aigpuDrmBatches batches;
  OK(aigpuDrmMoveBatches(move, 1, 5, &batches));
  size_t programs;
  OK(aigpuDrmBatchesSize(batches, &programs));
  CHECK(programs == (cost.commands + 4) / 5);
  aigpuDrmCost commands;
  OK(aigpuDrmBatchesCost(batches, &commands));
  CHECK(commands.commands == cost.commands && commands.read_bytes == length && commands.lanes == 2);
  aigpuDrmProgram first;
  OK(aigpuDrmBatchesAt(batches, 0, &first));
  OK(aigpuDrmProgramCost(first, &commands));
  CHECK(commands.commands == 5);
  DROP(first);
  DROP(move);
  DROP(src);
  DROP(dst);
  aigpuDrmBatchReport report;
  OK(aigpuDrmBatchesRun(batches, NULL, &report));
  OK(aigpuDrmBatchCheck(report));
  aigpuDrmBatchInfo done;
  OK(aigpuDrmBatchGet(report, &done));
  CHECK(done.complete == programs && done.reports == programs && done.retired == cost.commands);
  CHECK(done.service_count && done.written_bytes == length);
  aigpuDrmReport detail;
  OK(aigpuDrmBatchAt(report, programs - 1, &detail));
  DROP(report);
  OK(aigpuDrmReportCheck(detail));
  DROP(detail);
  memmove(bytes + skip, bytes, length);
  OK(aigpuDrmRegionInspect(object, actual, sizeof(actual), 0));
  CHECK(!memcmp(bytes, actual, sizeof(bytes)));

  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuDrmBridge bridge;
  OK(aigpuDrmBridgeCreate(lane, lease, &bridge));
  aigpuGraphExec graph;
  OK(aigpuDrmBatchesCompile(batches, bridge, NULL, &graph));
  OK(aigpuDrmRegionProtect(object, AIGPU_READ));
  OK(aigpuDrmBatchesRun(batches, NULL, &report));
  EXPECT(AIGPU_ACCESS_DENIED, aigpuDrmBatchCheck(report));
  OK(aigpuDrmBatchGet(report, &done));
  CHECK(!done.retired && !done.complete && done.reports == 1);
  RANGE(aigpuDrmBatchAt(report, 1, &detail));
  DROP(report);
  OK(aigpuDrmRegionProtect(object, AIGPU_READ_WRITE));
  DROP(batches);
  DROP(bridge);
  DROP(lease);
  aigpuGraphRun replay;
  aigpuTicket finish;
  OK(aigpuGraphLaunch(graph, lane, 0, NULL, &replay));
  OK(aigpuGraphRunCompletion(replay, &finish));
  DROP(replay);
  DROP(graph);
  complete(finish);
  memmove(bytes + skip, bytes, length);
  OK(aigpuDrmRegionInspect(object, actual, sizeof(actual), 0));
  CHECK(!memcmp(bytes, actual, sizeof(bytes)));
  DROP(object);
  DROP(lane);
  DROP(ctx);
}

static void strided(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion a = mapped(lease, 512, LOCAL);
  aigpuDrmRegion b = mapped(lease, 512, SYSTEM);
  aigpuDrmInstruction op = {
    .operation = AIGPU_DRM_BLIT, .destination = b, .source = a,
    .dst_row = 22, .dst_plane = 122, .src_row = 23, .src_plane = 141,
    .row_bytes = 19, .rows = 5, .planes = 3
  };
  aigpuDrmMove move;
  OK(aigpuDrmMoveCreate(&op, NULL, &move));
  aigpuDrmBatches batches;
  OK(aigpuDrmMoveBatches(move, 2, 10, &batches));
  DROP(move);
  aigpuDrmProgram program;
  OK(aigpuDrmProgramCreate(lease, 1, &op, &program));
  op = (aigpuDrmInstruction){.operation = AIGPU_DRM_FILL64, .destination = a, .value = UINT64_MAX};
  OK(aigpuDrmMoveCreate(&op, NULL, &move));
  aigpuDrmBatches fill_batches;
  OK(aigpuDrmMoveBatches(move, 1, 8, &fill_batches));
  DROP(move);
  aigpuDrmBatchReport report;
  OK(aigpuDrmBatchesRun(fill_batches, NULL, &report));
  OK(aigpuDrmBatchCheck(report));
  DROP(report);
  expect_bytes(a, 255);
  OK(aigpuDrmBatchesRun(batches, NULL, &report));
  OK(aigpuDrmBatchCheck(report));
  DROP(report);
  uint8_t first[512], second[512];
  OK(aigpuDrmRegionRead(b, first, sizeof(first), 0));
  fill(b, 0);
  aigpuDrmReport result;
  OK(aigpuDrmProgramRun(program, NULL, &result));
  OK(aigpuDrmReportCheck(result));
  OK(aigpuDrmRegionRead(b, second, sizeof(second), 0));
  CHECK(!memcmp(first, second, sizeof(first)));
  for (size_t i = 0; i < sizeof(first); ++i) {
    CHECK(first[i] == (i / 122 < 3 && i % 122 / 22 < 5 && i % 122 % 22 < 19 ? 255 : 0));
  }
  op.operation = AIGPU_DRM_SIGNAL;
  INVALID(aigpuDrmMoveCreate(&op, NULL, &move));
  DROP(result);
  DROP(fill_batches);
  DROP(batches);
  DROP(program);
  DROP(b);
  DROP(a);
  DROP(lease);
}

int main(void) {
  linear();
  strided();
  puts("runtime_b2 DRM C bounded moves, overlap and batched graph replay: PASS");
  return 0;
}

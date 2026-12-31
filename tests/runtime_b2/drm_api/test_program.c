// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void guarded(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion ready = mapped(lease, 8, SYSTEM);
  aigpuDrmRegion first = mapped(lease, 512, LOCAL);
  aigpuDrmRegion second = mapped(lease, 512, LOCAL);
  aigpuDrmInstruction ops[] = {
    {.operation = AIGPU_DRM_EXPECT, .source = ready, .value = info(ready).object.version},
    {.operation = AIGPU_DRM_WAIT, .source = ready, .value = 33, .comparison = AIGPU_DRM_GREATER},
    {.operation = AIGPU_DRM_COPY, .destination = second, .source = first},
    {.operation = AIGPU_DRM_FENCE, .scope = AIGPU_DRM_SCOPE_GPU},
    {.operation = AIGPU_DRM_FILL64, .lane = 3, .destination = first, .value = 0x5757575757575757ULL},
    {.operation = AIGPU_DRM_SIGNAL, .lane = 3, .destination = ready, .value = 34}
  };
  aigpuDrmProgram program;
  OK(aigpuDrmProgramCreate(lease, COUNT(ops), ops, &program));
  aigpuDrmCost cost;
  OK(aigpuDrmProgramCost(program, &cost));
  CHECK(cost.lanes == 9 && cost.submissions == 2 && cost.written_bytes == 1032);
  CHECK(cost.commands > COUNT(ops) && cost.padded_bytes >= cost.wire_bytes);
  INVALID(aigpuDrmProgramRun(program, NULL, NULL));
  aigpuDrmReport report;
  OK(aigpuDrmProgramRun(program, NULL, &report));
  OK(aigpuDrmReportCheck(report));
  expect_bytes(second, 0x57);
  aigpuDrmReportInfo metrics;
  OK(aigpuDrmReportGet(report, &metrics));
  CHECK(!metrics.status && metrics.lanes == 2 && metrics.completed == cost.commands);
  CHECK(metrics.attempts > metrics.completed && metrics.written_bytes == cost.written_bytes);
  aigpuDrmLane lane;
  OK(aigpuDrmReportLane(report, 0, &lane));
  CHECK(lane.waits && !lane.has_head && lane.completed == lane.commands);
  RANGE(aigpuDrmReportLane(report, 2, &lane));
  DROP(report);
  OK(aigpuDrmProgramRun(program, NULL, &report));
  BUSY(aigpuDrmReportCheck(report));
  CHECK(aigpuDrmLastFailure()->driver_errno == -ESTALE);
  DROP(report);
  DROP(program);

  ops[1].value = 40;
  OK(aigpuDrmProgramCreate(lease, 1, ops + 1, &program));
  aigpuDrmBudget options = {100, 0, 0x111};
  OK(aigpuDrmProgramRun(program, &options, &report));
  BUSY(aigpuDrmReportCheck(report));
  CHECK(aigpuDrmLastFailure()->driver_errno == -EINPROGRESS);
  OK(aigpuDrmReportLane(report, 0, &lane));
  CHECK(lane.has_head && lane.head.cookie == options.cookie && lane.head.observed == 34);
  DROP(report);
  DROP(program);
  DROP(first);
  DROP(second);
  DROP(ready);
  DROP(lease);
}

static void errors(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion ready = mapped(lease, 8, SYSTEM);
  aigpuDrmInstruction bad[] = {
    {.operation = 999},
    {.operation = AIGPU_DRM_EXPECT, .lane = 1, .source = ready, .value = 1},
    {.operation = AIGPU_DRM_COPY, .source = ready},
    {.operation = AIGPU_DRM_FENCE, .scope = 2},
    {.operation = AIGPU_DRM_FENCE, .source = ready},
    {.operation = AIGPU_DRM_FENCE, .comparison = 1},
    {.operation = AIGPU_DRM_FENCE, .row_bytes = 2},
    {.operation = AIGPU_DRM_FENCE, .value = 1},
    {.operation = AIGPU_DRM_WAIT, .source = ready, .comparison = 4},
    {.operation = AIGPU_DRM_WAIT, .source = ready, .scope = 1}
  };
  aigpuDrmProgram program = 238;
  for (size_t i = 0; i < COUNT(bad); ++i) {
    INVALID(aigpuDrmProgramCreate(lease, 1, &bad[i], &program));
    CHECK(program == 238);
  }
  RANGE(aigpuDrmProgramCreate(lease, SIZE_MAX, bad, &program));
  INVALID(aigpuDrmProgramCreate(lease, 1, NULL, &program));
  DROP(ready);
  DROP(lease);
}

int main(void) {
  guarded();
  errors();
  puts("runtime_b2 DRM C queue script checks, lane heads and stale guards: PASS");
  return 0;
}

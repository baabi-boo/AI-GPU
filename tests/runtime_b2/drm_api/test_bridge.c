// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void replay(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuDrmLease lease = reserve_memory(AIGPU_DRM_FAULT_SYSTEM, PAGE, 4 * PAGE);
  aigpuDrmRegion image = mapped(lease, 2 * PAGE, MANAGED);
  aigpuDrmRegion copy = mapped(lease, 2 * PAGE, SYSTEM);
  aigpuDrmBridge bridge;
  OK(aigpuDrmBridgeCreate(lane, lease, &bridge));
  aigpuBuffer buffer = allocate(ctx, 2 * PAGE);
  uint8_t data[2 * PAGE], actual[2 * PAGE];
  random_bytes(data, sizeof(data), 112);
  upload(lane, buffer, data, sizeof(data));
  aigpuCommand command;
  OK(aigpuDrmCommandPrefetch(bridge, image, SYSTEM, &command));
  run(lane, command);
  OK(aigpuDrmCommandUpload(bridge, image, buffer, 0, &command));
  run(lane, command);
  aigpuDrmInstruction op = {.operation = AIGPU_DRM_COPY, .destination = copy, .source = image};
  aigpuDrmProgram program;
  OK(aigpuDrmProgramCreate(lease, 1, &op, &program));
  OK(aigpuDrmCommandExecute(bridge, program, NULL, &command));
  DROP(program);
  run(lane, command);
  fill(image, 0);
  memset(actual, 0, sizeof(actual));
  upload(lane, buffer, actual, sizeof(actual));
  OK(aigpuDrmCommandDownload(bridge, buffer, copy, 0, &command));
  run(lane, command);
  readback(lane, buffer, actual, sizeof(actual));
  CHECK(!memcmp(data, actual, sizeof(data)));
  uint8_t value = 47;
  for (uint32_t paged = 0; paged < 2; ++paged) {
    OK(aigpuDrmCommandFill(bridge, image, &value, 1, 0, paged, &command));
    ++value;
    run(lane, command);
    expect_bytes(image, value - 1);
  }
  struct drm_aigpu_advice advice = {.preferred = LOCAL, .priority = 3};
  OK(aigpuDrmCommandAdvise(bridge, image, &advice, 0, &command));
  run(lane, command);
  struct drm_aigpu_pressure pressure = {.limit = 1, .priority = 4, .flags = DRM_AIGPU_TRIM_DRY_RUN};
  INVALID(aigpuDrmCommandTrim(bridge, &pressure, &command));
  pressure.flags = 0;
  OK(aigpuDrmCommandTrim(bridge, &pressure, &command));
  run(lane, command);
  OK(aigpuDrmCommandEvict(bridge, image, 0, &command));
  run(lane, command);
  expect_bytes(image, 48);
  OK(aigpuDrmCommandDiscard(bridge, image, 0, &command));
  run(lane, command);
  expect_bytes(image, 0);
  OK(aigpuDrmCommandFill(bridge, image, &value, 1, info(image).object.version, 1, &command));
  fill(image, 3);
  fail_work(lane, command, AIGPU_BUSY);
  expect_bytes(image, 3);
  DROP(buffer);
  DROP(copy);
  DROP(image);
  DROP(lease);
  DROP(bridge);
  DROP(lane);
  DROP(ctx);
}

int main(void) {
  replay();
  puts("runtime_b2 DRM C host stream bridge, copied inputs and async guard checks: PASS");
  return 0;
}

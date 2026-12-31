// SPDX-License-Identifier: Apache-2.0
#include "cases.h"

enum { LENGTH = 64, BYTES = LENGTH * 4 };

static aigpuNativePipeline make_plan(fixture test, aigpuNativeBuffer src, aigpuNativeBuffer dst) {
  aigpuNativeScratch slots[] = {{"a", BYTES, 256}, {"b", BYTES, 256}, {"c", BYTES, 256}};
  aigpuNativeBinding first = {src, AIGPU_READ, 0};
  aigpuNativeBinding last = {dst, AIGPU_WRITE, 8};
  aigpuNativeScratchArg workspace[][2] = {
    {{0, 8, AIGPU_WRITE}},
    {{0, 0, AIGPU_READ}, {1, 8, AIGPU_WRITE}},
    {{1, 0, AIGPU_READ}, {2, 8, AIGPU_WRITE}},
    {{2, 0, AIGPU_READ}}
  };
  affine fields[4];
  aigpuNativeStage stages[4];
  aigpuGeometry geometry;
  const aigpuDimensions block = {8, 1, 1}, items = {LENGTH, 1, 1};
  OK(aigpuNativeGeometryCover(items, block, 0, &geometry));
  for (uint32_t i = 0; i < 4; ++i) {
    fields[i] = (affine){0, 0, LENGTH, 1, 1, i + 5, 3 * i, 0};
    const aigpuNativeBinding* binding = i == 0 ? &first : i == 3 ? &last : NULL;
    stages[i].dispatch = (aigpuNativeDispatch){
      test.kernel, geometry, &fields[i], sizeof(affine), binding, binding != NULL
    };
    stages[i].scratch = workspace[i];
    stages[i].count = binding ? 1 : 2;
  }
  aigpuNativePipeline plan;
  workspace[0][0].mode = AIGPU_READ;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativePipelineCreate(3, slots, 4, stages, &plan));
  workspace[0][0].mode = AIGPU_WRITE;
  workspace[1][0].offset = 8;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativePipelineCreate(3, slots, 4, stages, &plan));
  workspace[1][0].offset = 0;
  OK(aigpuNativePipelineCreate(3, slots, 4, stages, &plan));
  aigpuNativeWorkspace info;
  OK(aigpuNativePipelineWorkspace(plan, &info));
  CHECK(info.alignment == 256 && info.bytes == 2 * BYTES);
  CHECK(info.peak_live == 2 * BYTES && info.sum_bytes == 3 * BYTES);
  CHECK(info.stages == 4 && info.slots == COUNT(slots));
  aigpuNativeScratchInfo slot[3];
  for (size_t i = 0; i < 3; ++i) {
    OK(aigpuNativePipelineSlot(plan, i, &slot[i]));
    CHECK(!strcmp(slot[i].name, slots[i].name) && slot[i].bytes == BYTES);
    CHECK(slot[i].first_stage == i && slot[i].last_stage == i + 1);
  }
  CHECK(slot[0].offset == slot[2].offset && slot[0].offset != slot[1].offset);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativePipelineSlot(plan, 3, &slot[0]));
  return plan;
}

static void verify(aigpuNativeQueue queue, aigpuNativeBuffer buffer) {
  uint32_t words[LENGTH];
  download(queue, buffer, words, BYTES, 0, NULL);
  for (uint32_t i = 0; i < LENGTH; ++i) {
    uint32_t expected = i;
    for (uint32_t j = 0; j < 4; ++j) {
      expected = expected * (j + 5) + j * 3;
    }
    CHECK(words[i] == expected);
  }
}

void check_pipeline(fixture test) {
  aigpuNativePoolOptions options;
  OK(aigpuNativePoolOptionsInit(&options));
  CHECK(options.struct_size == sizeof(options));
  options.page_bytes = 256;
  options.heap_bytes = 1024;
  options.capacity = 1024;
  options.idle_limit = 1024;
  aigpuNativePool pool;
  OK(aigpuNativePoolCreate(test.device, &options, &pool));
  aigpuNativeBuffer src = device_buffer(test, BYTES);
  aigpuNativeBuffer dst = device_buffer(test, BYTES);
  uint32_t input[LENGTH];
  for (unsigned i = 0; i < LENGTH; ++i) {
    input[i] = i;
  }
  aigpuNativeRegion view = full(src);
  aigpuNativeEvent event;
  OK(aigpuNativeQueueWrite(test.queue, &view, input, BYTES, 0, NULL, &event));
  await(event);
  aigpuNativePipeline plan = make_plan(test, src, dst);
  DROP(src);
  uint32_t owns;
  OK(aigpuNativePoolOwns(pool, dst, &owns));
  CHECK(!owns);

  aigpuNativeBuffer lease;
  OK(aigpuNativePoolAllocate(pool, 512, &lease));
  OK(aigpuNativePoolOwns(pool, lease, &owns));
  CHECK(owns);
  aigpuNativeLeaseInfo desc;
  OK(aigpuNativePoolLease(pool, lease, &desc));
  CHECK(desc.id && desc.heap_id && desc.address % 256 == 0 && desc.charged_bytes == 512);
  aigpuNativeBatch manual, bound;
  OK(aigpuNativePipelineBind(plan, lease, &manual));
  DROP(lease);
  OK(aigpuNativePipelineBindPool(plan, pool, &bound));
  EXPECT(AIGPU_OUT_OF_MEMORY, aigpuNativePoolAllocate(pool, 1, &lease));
  aigpuNativeHeaps snapshot;
  size_t count;
  OK(aigpuNativePoolHeaps(pool, &snapshot, &count));
  CHECK(count == 1);
  aigpuNativePoolStats stats;
  OK(aigpuNativePoolGetStats(pool, &stats));
  CHECK(stats.live_buffers == 2 && stats.charged_bytes == 1024 && stats.heaps == 1);
  aigpuCommand replay;
  OK(aigpuNativePipelinePoolCommand(test.bridge, plan, pool, &replay));
  DROP(plan);
  OK(aigpuRetain(replay));
  fail_work(test.lane, replay, AIGPU_OUT_OF_MEMORY);
  OK(aigpuNativeQueueBatch(test.queue, manual, 0, NULL, &event));
  DROP(manual);
  await(event);
  verify(test.queue, dst);
  OK(aigpuNativeQueueBatch(test.queue, bound, 0, NULL, &event));
  DROP(bound);
  await(event);
  verify(test.queue, dst);
  const uint8_t clear = 0;
  OK(aigpuNativeQueueFill(test.queue, dst, &clear, 1, 0, NULL, &event));
  await(event);
  run(test.lane, replay);
  verify(test.queue, dst);
  DROP(dst);
  size_t reclaimed;
  OK(aigpuNativePoolTrim(pool, 0, &reclaimed));
  CHECK(reclaimed == 1024);
  OK(aigpuNativePoolGetStats(pool, &stats));
  CHECK(!stats.live_buffers && !stats.capacity_bytes && stats.allocations == 3);
  DROP(pool);
  aigpuNativeHeapInfo heap;
  OK(aigpuNativeHeapsGet(snapshot, 0, &heap));
  CHECK(heap.id == desc.heap_id && heap.allocations == 2 && heap.bytes == 1024 && !heap.free_bytes);
  DROP(snapshot);
}

// SPDX-License-Identifier: Apache-2.0
#include "cases.h"

#include <pthread.h>

enum { WIDTH = 13, ROWS = 5, PLANES = 3, SIZE = WIDTH * ROWS * PLANES, SPAN = 1024 };

static void timeline(fixture test) {
  aigpuNativeTimeline counter;
  OK(aigpuNativeTimelineCreate(test.device, &counter));
  uint64_t value;
  OK(aigpuNativeTimelineValue(counter, &value));
  CHECK(value == 0);
  EXPECT(AIGPU_TIMEOUT, aigpuNativeTimelineWait(counter, 1, 1000000));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeTimelineWait(counter, 1, UINT64_MAX - 1));
  OK(aigpuNativeTimelineSignal(counter, 3));
  OK(aigpuNativeTimelineSignal(counter, 1));
  OK(aigpuNativeTimelineValue(counter, &value));
  CHECK(value == 3);
  aigpuNativeEvent event;
  EXPECT(AIGPU_INVALID_HANDLE, aigpuNativeQueueBarrier(test.queue, 1, &counter, &event));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeQueueBarrier(test.queue, 1, NULL, &event));
  OK(aigpuNativeQueueSignal(test.queue, counter, 22, 0, NULL, &event));
  OK(aigpuNativeTimelineWait(counter, 22, AIGPU_WAIT_FOREVER));
  OK(aigpuNativeTimelineValue(counter, &value));
  CHECK(value == 22);
  DROP(counter);
  await(event);
}

static void guarded(fixture test, aigpuNativeQueue other) {
  aigpuNativeMemoryInfo before, after;
  OK(aigpuNativeDeviceMemory(test.device, &before));
  aigpuNativeBuffer src, dst, view;
  OK(aigpuNativeAllocate(test.device, SPAN, AIGPU_PHYSICAL, &src));
  dst = device_buffer(test, SPAN);
  OK(aigpuNativeSlice(src, 29, SPAN - 29, &view));
  aigpuNativeBufferInfo input, slice;
  OK(aigpuNativeBufferGetInfo(src, &input));
  OK(aigpuNativeBufferGetInfo(view, &slice));
  CHECK(slice.address == input.address + 29 && slice.offset == 29 && slice.bytes == SPAN - 29);
  CHECK(slice.placement == AIGPU_PHYSICAL);
  uint32_t yes;
  OK(aigpuNativeBufferContains(src, view, &yes));
  CHECK(yes);
  OK(aigpuNativeBufferOverlaps(view, dst, &yes));
  CHECK(!yes);
  DROP(src);

  aigpuNativeRegion source = {view, WIDTH, ROWS, PLANES, 16, 100};
  aigpuNativeRegion target = {dst, WIDTH, ROWS, PLANES, 23, 173};
  aigpuNativeRegionInfo layout;
  OK(aigpuNativeRegionDescribe(&target, &layout));
  CHECK(layout.packed_bytes == SIZE && !layout.contiguous);
  CHECK(layout.span_bytes == 2 * 173 + 4 * 23 + WIDTH && layout.slice_pitch == 173);
  aigpuNativeRegion bad = source;
  bad.slice_pitch = 10;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeRegionDescribe(&bad, &layout));
  bad.slice_pitch = SIZE_MAX;
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeRegionDescribe(&bad, &layout));
  aigpuNativeRegion whole = full(dst);
  aigpuNativeDownload too_large;
  EXPECT(AIGPU_QUEUE_FULL, aigpuNativeQueueRead(other, &whole, 0, NULL, &too_large));
  aigpuNativeEvent waits[2], copy, ready, sync;
  uint8_t pattern = 0x91;
  uint8_t data[SIZE], expected[SPAN];
  memset(expected, pattern, sizeof(expected));
  for (size_t i = 0; i < SIZE; ++i) {
    data[i] = (uint8_t)(i * 11 + 9);
    expected[i / (WIDTH * ROWS) * 173 + i / WIDTH % ROWS * 23 + i % WIDTH] = data[i];
  }
  OK(aigpuNativeQueueFill(test.queue, dst, &pattern, 1, 0, NULL, &waits[0]));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeQueueWrite(other, &source, NULL, SIZE, 0, NULL, &waits[1]));
  OK(aigpuNativeQueueWrite(other, &source, data, SIZE, 0, NULL, &waits[1]));
  memset(data, 0, sizeof(data));
  OK(aigpuNativeQueueCopy(test.queue, &target, &source, 2, waits, &copy));
  DROP(view);
  OK(aigpuNativeQueueFlush(test.queue));
  OK(aigpuNativeQueueBarrier(other, 1, &copy, &sync));
  OK(aigpuNativeWaitAll(2, waits, AIGPU_WAIT_FOREVER));
  OK(aigpuNativeWaitAll(2, waits, 0));
  vx_profile_info_t profile;
  EXPECT(AIGPU_NOT_SUPPORTED, aigpuNativeEventProfile(waits[1], &profile));
  uint64_t id1, id2;
  OK(aigpuNativeEventId(waits[1], &id1));
  OK(aigpuNativeEventId(copy, &id2));
  CHECK(id1 < id2);
  DROP(waits[0]);
  DROP(waits[1]);

  aigpuNativeDownload read;
  OK(aigpuNativeQueueRead(test.queue, &whole, 1, &sync, &read));
  DROP(sync);
  DROP(dst);
  OK(aigpuNativeDownloadEvent(read, &ready));
  OK(aigpuNativeEventWait(ready, UINT64_C(10000000000)));
  OK(aigpuNativeEventQuery(ready));
  OK(aigpuNativeEventWait(copy, 0));
  OK(aigpuNativeEventProfile(copy, &profile));
  CHECK(profile.queued_ns <= profile.start_ns && profile.start_ns <= profile.end_ns);
  DROP(copy);
  DROP(ready);
  size_t size;
  OK(aigpuNativeDownloadCopy(read, NULL, 0, &size));
  CHECK(size == SPAN);
  uint8_t actual[SPAN];
  memset(actual, 0xa7, sizeof(actual));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuNativeDownloadCopy(read, actual, SPAN - 1, &size));
  CHECK(size == SPAN && actual[0] == 0xa7);
  OK(aigpuNativeDownloadCopy(read, actual, SPAN, &size));
  CHECK(size == SPAN && !memcmp(actual, expected, SPAN));
  DROP(read);
  OK(aigpuNativeDeviceCollect(test.device, &size));
  OK(aigpuNativeDeviceMemory(test.device, &after));
  CHECK(after.free_bytes == before.free_bytes && after.used_bytes == before.used_bytes);
}

typedef struct {
  aigpuNativeQueue queue;
  aigpuNativeBuffer storage;
  unsigned ordinal;
} task;

static void* worker(void* data) {
  task* work = data;
  aigpuNativeRegion region = full(work->storage);
  uint8_t sequence[128], received[128];
  for (unsigned i = 0; i < 16; ++i) {
    for (size_t j = 0; j < sizeof(sequence); ++j) {
      sequence[j] = (uint8_t)(work->ordinal * 137 + i * 17 + j);
    }
    aigpuNativeEvent event;
    OK(aigpuNativeQueueWrite(work->queue, &region, sequence, sizeof(sequence), 0, NULL, &event));
    download(work->queue, work->storage, received, sizeof(received), 1, &event);
    DROP(event);
    CHECK(!memcmp(sequence, received, sizeof(received)));
  }
  DROP(work->storage);
  DROP(work->queue);
  return NULL;
}

static void concurrent(fixture test) {
  pthread_t threads[6];
  task work[6];
  aigpuNativeBuffer all = device_buffer(test, 128 * COUNT(work));
  for (unsigned i = 0; i < COUNT(work); ++i) {
    OK(aigpuNativeSlice(all, i * 128, 128, &work[i].storage));
    OK(aigpuRetain(test.queue));
    work[i].queue = test.queue;
    work[i].ordinal = i;
    CHECK(!pthread_create(&threads[i], NULL, worker, &work[i]));
  }
  DROP(all);
  for (size_t i = 0; i < COUNT(work); ++i) {
    CHECK(!pthread_join(threads[i], NULL));
  }
}

void check_dma(fixture test) {
  timeline(test);
  aigpuNativeQueueOptions options;
  OK(aigpuNativeQueueOptionsInit(&options));
  CHECK(options.profiling == 1 && options.struct_size == sizeof(options));
  aigpuNativeQueue other;
  options.profiling = 3;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuNativeQueueCreate(test.device, &options, &other));
  options.priority = AIGPU_PRIORITY_HIGH;
  options.profiling = 0;
  options.staging_bytes = SIZE;
  OK(aigpuNativeQueueCreate(test.device, &options, &other));
  guarded(test, other);
  DROP(other);
  concurrent(test);
}

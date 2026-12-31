// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_C_NATIVE_CASES_H
#define AIGPU_C_NATIVE_CASES_H

#include "../capi/check.h"
#include <aigpu/graph.h>
#include <aigpu/native_pool.h>

typedef struct {
  uint64_t source;
  uint64_t destination;
  uint32_t width;
  uint32_t rows;
  uint32_t slices;
  uint32_t scale;
  uint32_t bias;
  uint32_t reserved;
} affine;

_Static_assert(sizeof(affine) == 40, "affine3 parameters");

typedef struct {
  aigpuNativeDevice device;
  aigpuNativeQueue queue;
  aigpuNativeModule module;
  aigpuNativeKernel kernel;
  aigpuContext ctx;
  aigpuStream lane;
  aigpuNativeBridge bridge;
} fixture;

static inline aigpuNativeBuffer device_buffer(fixture test, size_t bytes) {
  aigpuNativeBuffer output;
  OK(aigpuNativeAllocate(test.device, bytes, AIGPU_REGULAR, &output));
  return output;
}

static inline aigpuNativeRegion full(aigpuNativeBuffer buffer) {
  aigpuNativeRegion result;
  OK(aigpuNativeRegionInit(buffer, &result));
  return result;
}

static inline void await(aigpuNativeEvent event) {
  OK(aigpuNativeEventWait(event, AIGPU_WAIT_FOREVER));
  DROP(event);
}

static inline void download(aigpuNativeQueue queue, aigpuNativeBuffer storage,
                            void* data, size_t bytes, size_t count,
                            const aigpuNativeEvent* waits) {
  aigpuNativeRegion region = full(storage);
  aigpuNativeDownload result;
  OK(aigpuNativeQueueRead(queue, &region, count, waits, &result));
  size_t size;
  OK(aigpuNativeDownloadCopy(result, data, bytes, &size));
  CHECK(size == bytes);
  DROP(result);
}

void check_dma(fixture test);
void check_dispatch(fixture test);
void check_pipeline(fixture test);
void check_client(fixture test);

#endif

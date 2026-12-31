// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_NATIVE_POOL_H
#define AIGPU_B2_NATIVE_POOL_H

#include <aigpu/native_kernel.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuNativePool;
typedef aigpuHandle aigpuNativeHeaps;
typedef aigpuHandle aigpuNativePipeline;

enum {
  AIGPU_TYPE_NATIVE_POOL = 63,
  AIGPU_TYPE_NATIVE_HEAPS = 64,
  AIGPU_TYPE_NATIVE_PIPELINE = 65
};

typedef struct {
  size_t struct_size;
  size_t page_bytes;
  size_t heap_bytes;
  size_t capacity;
  size_t idle_limit;
  aigpuPlacement placement;
} aigpuNativePoolOptions;

typedef struct {
  size_t heaps;
  size_t backing_bytes;
  size_t capacity_bytes;
  size_t idle_bytes;
  size_t live_buffers;
  size_t requested_bytes;
  size_t charged_bytes;
  size_t peak_requested;
  size_t peak_charged;
  size_t peak_capacity;
  uint64_t allocations;
  uint64_t heap_allocations;
  uint64_t evictions;
} aigpuNativePoolStats;

typedef struct {
  uint64_t id;
  size_t bytes;
  size_t free_bytes;
  size_t largest_free;
  size_t allocations;
} aigpuNativeHeapInfo;

typedef struct {
  uint64_t id;
  uint64_t heap_id;
  uint64_t address;
  size_t requested_bytes;
  size_t charged_bytes;
} aigpuNativeLeaseInfo;

// Pool capacity counts usable heap bytes before alignment overhead.
// Request and charge figures cover live leases, including those retained
// in commands, pending queue payloads and view handles.
aigpuResult aigpuNativePoolOptionsInit(aigpuNativePoolOptions* options);
aigpuResult aigpuNativePoolCreate(aigpuNativeDevice device, const aigpuNativePoolOptions* options,
                                  aigpuNativePool* pool);
aigpuResult aigpuNativePoolGetStats(aigpuNativePool pool, aigpuNativePoolStats* stats);
aigpuResult aigpuNativePoolAllocate(aigpuNativePool pool, size_t bytes, aigpuNativeBuffer* buffer);
aigpuResult aigpuNativePoolOwns(aigpuNativePool pool, aigpuNativeBuffer buffer, uint32_t* owns);
aigpuResult aigpuNativePoolLease(aigpuNativePool pool, aigpuNativeBuffer buffer,
                                 aigpuNativeLeaseInfo* info);
aigpuResult aigpuNativePoolTrim(aigpuNativePool pool, size_t keep_idle, size_t* reclaimed);

// An immutable snapshot keeps the returned count and heap records coherent.
aigpuResult aigpuNativePoolHeaps(aigpuNativePool pool, aigpuNativeHeaps* heaps, size_t* count);
aigpuResult aigpuNativeHeapsGet(aigpuNativeHeaps heaps, size_t position, aigpuNativeHeapInfo* info);

typedef struct {
  const char* name;
  size_t bytes;
  size_t alignment;
} aigpuNativeScratch;

typedef struct {
  size_t slot;
  size_t offset;
  aigpuAccess mode;
} aigpuNativeScratchArg;

typedef struct {
  aigpuNativeDispatch dispatch;
  const aigpuNativeScratchArg* scratch;
  size_t count;
} aigpuNativeStage;

typedef struct {
  size_t stages;
  size_t slots;
  size_t bytes;
  size_t alignment;
  size_t sum_bytes;
  size_t peak_live;
} aigpuNativeWorkspace;

typedef struct {
  char name[AIGPU_LABEL_CAPACITY];
  size_t bytes;
  size_t alignment;
  size_t offset;
  size_t first_stage;
  size_t last_stage;
} aigpuNativeScratchInfo;

// Stages run in submission order. Each scratch slot must start with a
// full write. Bind it once per consuming stage with the parameter offset
// of an 8-byte address. Lifetimes include both endpoint stages.
aigpuResult aigpuNativePipelineCreate(size_t slot_count, const aigpuNativeScratch* slots,
                                      size_t stage_count, const aigpuNativeStage* stages,
                                      aigpuNativePipeline* pipeline);
aigpuResult aigpuNativePipelineWorkspace(aigpuNativePipeline pipeline, aigpuNativeWorkspace* info);
aigpuResult aigpuNativePipelineSlot(aigpuNativePipeline pipeline, size_t slot,
                                    aigpuNativeScratchInfo* info);

// Bind reserves the workspace immediately for the lifetime of the batch.
// PoolCommand acquires a fresh lease when each host command executes.
aigpuResult aigpuNativePipelineBind(aigpuNativePipeline pipeline, aigpuNativeBuffer workspace,
                                    aigpuNativeBatch* batch);
aigpuResult aigpuNativePipelineBindPool(aigpuNativePipeline pipeline, aigpuNativePool pool,
                                        aigpuNativeBatch* batch);
aigpuResult aigpuNativePipelinePoolCommand(aigpuNativeBridge bridge, aigpuNativePipeline pipeline,
                                           aigpuNativePool pool, aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif

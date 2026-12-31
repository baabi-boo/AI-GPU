// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_NATIVE_KERNEL_H
#define AIGPU_B2_NATIVE_KERNEL_H

#include <aigpu/native.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuNativeImage;
typedef aigpuHandle aigpuNativeModule;
typedef aigpuHandle aigpuNativeKernel;
typedef aigpuHandle aigpuNativeLaunch;
typedef aigpuHandle aigpuNativeBatch;
typedef aigpuHandle aigpuNativeClient;

enum {
  AIGPU_TYPE_NATIVE_IMAGE = 57,
  AIGPU_TYPE_NATIVE_MODULE = 58,
  AIGPU_TYPE_NATIVE_KERNEL = 59,
  AIGPU_TYPE_NATIVE_LAUNCH = 60,
  AIGPU_TYPE_NATIVE_BATCH = 61,
  AIGPU_TYPE_NATIVE_CLIENT = 62
};

typedef struct {
  size_t struct_size;
  size_t file_bytes;
  uint64_t memory_bytes;
  size_t entries;
} aigpuNativeImageLimits;

typedef struct {
  uint64_t base;
  uint64_t memory_bytes;
  size_t payload_bytes;
  size_t entries;
} aigpuNativeImageInfo;

typedef struct {
  uint32_t x;
  uint32_t y;
  uint32_t z;
} aigpuDimensions;

typedef struct {
  aigpuDimensions grid;
  aigpuDimensions block;
  aigpuDimensions cluster;
  uint32_t local_bytes;
} aigpuGeometry;

typedef struct {
  uint32_t dimensions;
  uint32_t threads_per_block;
  uint32_t warps_per_block;
  uint32_t blocks_per_cluster;
  uint32_t clusters_per_core;
  uint32_t idle_lanes_per_block;
  uint64_t grid_blocks;
  uint64_t grid_threads;
  uint64_t minimum_waves;
} aigpuOccupancy;

#define AIGPU_NATIVE_INDIRECT SIZE_MAX
#define AIGPU_NATIVE_MAX_BATCH 32u

typedef struct {
  aigpuNativeBuffer buffer;
  aigpuAccess mode;
  size_t offset;
} aigpuNativeBinding;

typedef struct {
  aigpuNativeKernel kernel;
  aigpuGeometry geometry;
  const void* initial;
  size_t bytes;
  const aigpuNativeBinding* bindings;
  size_t count;
} aigpuNativeDispatch;

typedef struct {
  aigpuGeometry geometry;
  aigpuOccupancy occupancy;
  size_t bytes;
  size_t bindings;
} aigpuNativeLaunchInfo;

// Load only trusted, compatible Vortex binaries. The runtime checks
// metadata and ranges. Device code and parameter ABI remain caller-owned.
aigpuResult aigpuNativeImageLimitsInit(aigpuNativeImageLimits* limits);
aigpuResult aigpuNativeImageRead(const char* path, const aigpuNativeImageLimits* limits,
                                 aigpuNativeImage* image);
aigpuResult aigpuNativeImageParse(const void* data, size_t bytes,
                                  const aigpuNativeImageLimits* limits, aigpuNativeImage* image);
aigpuResult aigpuNativeImageGetInfo(aigpuNativeImage image, aigpuNativeImageInfo* info);
aigpuResult aigpuNativeImageEntry(aigpuNativeImage image, size_t position, uint64_t* pc,
                                  char* name, size_t capacity, size_t* bytes);
aigpuResult aigpuNativeModuleLoad(aigpuNativeDevice device, aigpuNativeImage image,
                                  aigpuNativeModule* module);
aigpuResult aigpuNativeModuleKernel(aigpuNativeModule module, const char* name,
                                    aigpuNativeKernel* kernel);
aigpuResult aigpuNativeKernelInfo(aigpuNativeKernel kernel, uint64_t* pc, aigpuDimensions* hint);

// Dimension values are positive. Set unused axes to one. Cover rounds
// up each grid dimension. The kernel must guard partial blocks.
aigpuResult aigpuNativeGeometryCover(aigpuDimensions items, aigpuDimensions block,
                                     uint32_t local_bytes, aigpuGeometry* geometry);
aigpuResult aigpuNativeOccupancy(aigpuNativeDevice device, const aigpuGeometry* geometry,
                                 aigpuOccupancy* occupancy);

// LaunchCreate snapshots the parameter bytes (zeroes when initial is null)
// and retains all declared buffers. Each direct binding patches one
// 8-byte aligned little-endian device address into the parameter block.
// AIGPU_NATIVE_INDIRECT retains an indirectly referenced buffer instead.
// Declare all reachable buffers even when using indirect addressing.
aigpuResult aigpuNativeLaunchCreate(const aigpuNativeDispatch* dispatch, aigpuNativeLaunch* launch);
aigpuResult aigpuNativeLaunchGetInfo(aigpuNativeLaunch launch, aigpuNativeLaunchInfo* info);
aigpuResult aigpuNativeLaunchParams(aigpuNativeLaunch launch, void* destination,
                                    size_t capacity, size_t* bytes);
aigpuResult aigpuNativeBatchCreate(size_t count, const aigpuNativeLaunch* launches,
                                   aigpuNativeBatch* batch);
aigpuResult aigpuNativeBatchSize(aigpuNativeBatch batch, size_t* count, size_t* bytes);
aigpuResult aigpuNativeBatchLaunch(aigpuNativeBatch batch, size_t position, aigpuNativeLaunch* launch);
aigpuResult aigpuNativeQueueLaunch(aigpuNativeQueue queue, aigpuNativeLaunch launch,
                                   size_t count, const aigpuNativeEvent* waits,
                                   aigpuNativeEvent* event);
aigpuResult aigpuNativeQueueBatch(aigpuNativeQueue queue, aigpuNativeBatch batch,
                                  size_t count, const aigpuNativeEvent* waits,
                                  aigpuNativeEvent* event);
aigpuResult aigpuNativeLaunchCommand(aigpuNativeBridge bridge, aigpuNativeLaunch launch,
                                     aigpuCommand* command);
aigpuResult aigpuNativeBatchCommand(aigpuNativeBridge bridge, aigpuNativeBatch batch,
                                    aigpuCommand* command);

typedef struct {
  aigpuNativeBuffer buffer;
  aigpuAccess mode;
} aigpuNativeUse;

typedef struct {
  vx_buffer_h allocation;
  size_t offset;
  size_t bytes;
  uint64_t address;
  aigpuAccess mode;
} aigpuNativeArgument;

// Borrowed raw handles are valid only during the call. A module is
// optional. Use only the provided queue for submissions. Do not release,
// retain, map, signal or reconfigure borrowed objects. Keep client-owned
// host pointers live until all operations using them complete. The
// adapter finishes the queue before returning to its caller.
typedef aigpuResult (*aigpuNativeFunction)(
    void* data, vx_device_h device, vx_queue_h queue, vx_module_h module,
    const aigpuNativeArgument* device_args, size_t device_count,
    const aigpuArgument* host_args, size_t host_count);

// The optional destroy callback follows aigpuCallbackCreate ownership.
// The client retains the module (zero for none) and its device operands.
aigpuResult aigpuNativeClientCreate(aigpuNativeFunction function, void* data,
                                    aigpuDestroyFunction destroy, aigpuNativeModule module,
                                    size_t count, const aigpuNativeUse* buffers,
                                    aigpuNativeClient* client);
aigpuResult aigpuNativeQueueExclusive(aigpuNativeQueue queue, aigpuNativeClient client);
aigpuResult aigpuNativeClientCommand(aigpuNativeBridge bridge, aigpuNativeClient client,
                                     const char* label, size_t count, const aigpuUse* buffers,
                                     aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif

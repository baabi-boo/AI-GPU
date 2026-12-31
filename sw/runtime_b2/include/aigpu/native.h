// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_NATIVE_H
#define AIGPU_B2_NATIVE_H

#include <aigpu.h>
#include <vortex2.h>

#ifdef __cplusplus
extern "C" {
#endif

// The native extension shares the host library's handle table. Use
// aigpuRetain and aigpuRelease for every owned native handle.
typedef aigpuHandle aigpuNativeDevice;
typedef aigpuHandle aigpuNativeQueue;
typedef aigpuHandle aigpuNativeBuffer;
typedef aigpuHandle aigpuNativeEvent;
typedef aigpuHandle aigpuNativeTimeline;
typedef aigpuHandle aigpuNativeDownload;
typedef aigpuHandle aigpuNativeBridge;

enum {
  AIGPU_TYPE_NATIVE_DEVICE = 50,
  AIGPU_TYPE_NATIVE_QUEUE = 51,
  AIGPU_TYPE_NATIVE_BUFFER = 52,
  AIGPU_TYPE_NATIVE_EVENT = 53,
  AIGPU_TYPE_NATIVE_TIMELINE = 54,
  AIGPU_TYPE_NATIVE_DOWNLOAD = 55,
  AIGPU_TYPE_NATIVE_BRIDGE = 56
};

typedef uint32_t aigpuPlacement;
enum {
  AIGPU_REGULAR = 0,
  AIGPU_PHYSICAL = 1
};

typedef struct {
  uint32_t ordinal;
  uint64_t version;
  uint64_t isa;
  uint32_t xlen;
  uint32_t threads;
  uint32_t warps;
  uint32_t cores;
  uint32_t clusters;
  uint32_t cores_per_socket;
  uint32_t issue_width;
  uint32_t line_bytes;
  uint32_t banks;
  uint64_t bank_bytes;
  uint64_t global_bytes;
  uint64_t local_bytes;
  uint64_t clock_mhz;
  uint64_t peak_mb_per_second;
  uint32_t vm;
  uint64_t pinned_bytes;
} aigpuNativeDeviceInfo;

typedef struct {
  uint64_t free_bytes;
  uint64_t used_bytes;
  uint64_t pinned_free;
} aigpuNativeMemoryInfo;

typedef struct {
  size_t struct_size;
  aigpuPriority priority;
  uint32_t profiling;
  size_t capacity;
  size_t staging_bytes;
} aigpuNativeQueueOptions;

typedef struct {
  uint64_t submitted;
  uint64_t retired;
  uint64_t failed;
  uint64_t launches;
  uint64_t batches;
  uint64_t host_to_device;
  uint64_t device_to_host;
  uint64_t device_to_device;
  uint64_t filled;
  size_t in_flight;
  size_t staging_bytes;
  size_t peak_in_flight;
  size_t peak_staging_bytes;
} aigpuNativeQueueStats;

typedef struct {
  uint64_t address;
  size_t offset;
  size_t bytes;
  aigpuPlacement placement;
} aigpuNativeBufferInfo;

typedef struct {
  aigpuNativeBuffer buffer;
  size_t width;
  size_t rows;
  size_t slices;
  size_t row_pitch;
  size_t slice_pitch;
} aigpuNativeRegion;

typedef struct {
  size_t row_pitch;
  size_t slice_pitch;
  size_t packed_bytes;
  size_t span_bytes;
  uint32_t contiguous;
} aigpuNativeRegionInfo;

// VORTEX_DRIVER must explicitly match driver. Keep environment and
// driver fixed in this process. One dispatcher session may be live.
// All queues, allocations and issued events retain that session.
aigpuResult aigpuNativeDeviceCount(uint32_t* count);
aigpuResult aigpuNativeDeviceOpen(const char* driver, uint32_t ordinal, aigpuNativeDevice* device);
aigpuResult aigpuNativeDeviceGetInfo(aigpuNativeDevice device, aigpuNativeDeviceInfo* info);
aigpuResult aigpuNativeDeviceMemory(aigpuNativeDevice device, aigpuNativeMemoryInfo* info);
aigpuResult aigpuNativeDeviceCollect(aigpuNativeDevice device, size_t* retired);

aigpuResult aigpuNativeQueueOptionsInit(aigpuNativeQueueOptions* options);
aigpuResult aigpuNativeQueueCreate(aigpuNativeDevice device, const aigpuNativeQueueOptions* options,
                                   aigpuNativeQueue* queue);
aigpuResult aigpuNativeQueueGetStats(aigpuNativeQueue queue, aigpuNativeQueueStats* stats);
aigpuResult aigpuNativeQueueFlush(aigpuNativeQueue queue);
aigpuResult aigpuNativeQueueFinish(aigpuNativeQueue queue);

// Native memory is uninitialized. The address includes the slice offset.
// This device address cannot be dereferenced by host code.
aigpuResult aigpuNativeAllocate(aigpuNativeDevice device, size_t bytes, aigpuPlacement placement,
                                aigpuNativeBuffer* buffer);
aigpuResult aigpuNativeSlice(aigpuNativeBuffer buffer, size_t offset, size_t bytes,
                             aigpuNativeBuffer* slice);
aigpuResult aigpuNativeBufferGetInfo(aigpuNativeBuffer buffer, aigpuNativeBufferInfo* info);
aigpuResult aigpuNativeBufferContains(aigpuNativeBuffer outer, aigpuNativeBuffer inner,
                                      uint32_t* contains);
aigpuResult aigpuNativeBufferOverlaps(aigpuNativeBuffer first, aigpuNativeBuffer second,
                                      uint32_t* overlaps);

// RegionInit describes the whole buffer as a single row. A region does
// not retain its buffer. Pitches and widths are in bytes. A zero pitch
// selects the natural packed pitch for that dimension.
aigpuResult aigpuNativeRegionInit(aigpuNativeBuffer buffer, aigpuNativeRegion* region);
aigpuResult aigpuNativeRegionDescribe(const aigpuNativeRegion* region, aigpuNativeRegionInfo* info);

// Queue operations retain operands until retirement. Use explicit native
// wait lists for cross-queue DMA. The host side of every transfer is packed.
// Writes and fill patterns are captured before the submit call returns.
aigpuResult aigpuNativeQueueWrite(aigpuNativeQueue queue, const aigpuNativeRegion* destination,
                                  const void* source, size_t bytes, size_t count,
                                  const aigpuNativeEvent* waits, aigpuNativeEvent* event);
aigpuResult aigpuNativeQueueRead(aigpuNativeQueue queue, const aigpuNativeRegion* source,
                                 size_t count, const aigpuNativeEvent* waits,
                                 aigpuNativeDownload* download);
aigpuResult aigpuNativeQueueCopy(aigpuNativeQueue queue, const aigpuNativeRegion* destination,
                                 const aigpuNativeRegion* source, size_t count,
                                 const aigpuNativeEvent* waits, aigpuNativeEvent* event);
aigpuResult aigpuNativeQueueFill(aigpuNativeQueue queue, aigpuNativeBuffer destination,
                                 const void* pattern, size_t bytes, size_t count,
                                 const aigpuNativeEvent* waits, aigpuNativeEvent* event);
aigpuResult aigpuNativeQueueBarrier(aigpuNativeQueue queue, size_t count,
                                    const aigpuNativeEvent* waits, aigpuNativeEvent* event);
aigpuResult aigpuNativeDownloadEvent(aigpuNativeDownload download, aigpuNativeEvent* event);
aigpuResult aigpuNativeDownloadCopy(aigpuNativeDownload download, void* destination,
                                    size_t capacity, size_t* bytes);

// Native events are immutable completions. Query returns AIGPU_PENDING
// or a terminal status. WaitAll consumes one timeout budget in array order.
// Profiles use host queue timestamps and require a profiling-enabled queue.
aigpuResult aigpuNativeEventId(aigpuNativeEvent event, uint64_t* id);
aigpuResult aigpuNativeEventQuery(aigpuNativeEvent event);
aigpuResult aigpuNativeEventWait(aigpuNativeEvent event, uint64_t timeout_ns);
aigpuResult aigpuNativeWaitAll(size_t count, const aigpuNativeEvent* events, uint64_t timeout_ns);
aigpuResult aigpuNativeEventProfile(aigpuNativeEvent event, vx_profile_info_t* profile);

// Timelines are monotonic counters. They cannot be passed as queue waits.
aigpuResult aigpuNativeTimelineCreate(aigpuNativeDevice device, aigpuNativeTimeline* timeline);
aigpuResult aigpuNativeTimelineValue(aigpuNativeTimeline timeline, uint64_t* value);
aigpuResult aigpuNativeTimelineSignal(aigpuNativeTimeline timeline, uint64_t value);
aigpuResult aigpuNativeTimelineWait(aigpuNativeTimeline timeline, uint64_t value,
                                    uint64_t timeout_ns);
aigpuResult aigpuNativeQueueSignal(aigpuNativeQueue queue, aigpuNativeTimeline timeline,
                                   uint64_t value, size_t count,
                                   const aigpuNativeEvent* waits, aigpuNativeEvent* event);

// Bridges return regular replayable host commands. The stream selects
// the context. Use that context for all bridges on this device. Bridge
// ordering covers bridge work only. Synchronize direct queue use separately.
aigpuResult aigpuNativeBridgeCreate(aigpuStream stream, aigpuNativeQueue queue,
                                    aigpuNativeBridge* bridge);
aigpuResult aigpuNativeUploadCommand(aigpuNativeBridge bridge, const aigpuNativeRegion* destination,
                                     aigpuBuffer source, aigpuCommand* command);
aigpuResult aigpuNativeDownloadCommand(aigpuNativeBridge bridge, aigpuBuffer destination,
                                       const aigpuNativeRegion* source, aigpuCommand* command);
aigpuResult aigpuNativeFillCommand(aigpuNativeBridge bridge, aigpuNativeBuffer destination,
                                   const void* pattern, size_t bytes, aigpuCommand* command);
aigpuResult aigpuNativeCopyCommand(aigpuNativeBridge bridge, const aigpuNativeRegion* destination,
                                   const aigpuNativeRegion* source, aigpuCommand* command);
aigpuResult aigpuNativeBarrierCommand(aigpuNativeBridge bridge, aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif

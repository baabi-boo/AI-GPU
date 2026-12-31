// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_MEMORY_H
#define AIGPU_B2_MEMORY_H

#include <aigpu.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuSpace;
typedef aigpuHandle aigpuVirtualRange;
typedef aigpuHandle aigpuPhysicalMemory;
typedef aigpuHandle aigpuMappings;
typedef aigpuHandle aigpuFaults;
typedef aigpuHandle aigpuManagedBuffer;
typedef aigpuHandle aigpuHostMapping;
typedef aigpuHandle aigpuPages;

enum {
  AIGPU_TYPE_SPACE = 30,
  AIGPU_TYPE_VIRTUAL_RANGE = 31,
  AIGPU_TYPE_PHYSICAL_MEMORY = 32,
  AIGPU_TYPE_MAPPINGS = 33,
  AIGPU_TYPE_FAULTS = 34,
  AIGPU_TYPE_MANAGED_BUFFER = 35,
  AIGPU_TYPE_HOST_MAPPING = 36,
  AIGPU_TYPE_PAGES = 37
};

typedef uint32_t aigpuPermission;
enum {
  AIGPU_PERMIT_NONE = 0,
  AIGPU_PERMIT_READ = 1,
  AIGPU_PERMIT_WRITE = 2,
  AIGPU_PERMIT_READ_WRITE = 3
};

typedef uint32_t aigpuMappingAction;
enum {
  AIGPU_MAP = 0,
  AIGPU_COMMIT = 1,
  AIGPU_UNMAP = 2,
  AIGPU_PROTECT = 3
};

typedef uint32_t aigpuReleaseMode;
enum {
  AIGPU_REQUIRE_UNMAPPED = 0,
  AIGPU_DISCARD_MAPPINGS = 1
};

typedef struct {
  size_t struct_size;
  size_t base;
  size_t bytes;
  size_t page_size;
  size_t reservation_limit;
  size_t mapping_limit;
  size_t fault_capacity;
} aigpuSpaceOptions;

typedef struct {
  size_t struct_size;
  size_t alignment;
  size_t leading_guard_pages;
  size_t trailing_guard_pages;
  size_t address;
} aigpuReserveOptions;

typedef struct {
  uint64_t reservation_id;
  size_t address;
  size_t bytes;
  uint32_t active;
} aigpuVirtualInfo;

typedef struct {
  uint64_t allocation_id;
  size_t offset;
  size_t bytes;
} aigpuPhysicalInfo;

typedef struct {
  aigpuVirtualRange range;
  aigpuAccess mode;
} aigpuVirtualUse;

typedef struct {
  aigpuMappingAction action;
  aigpuVirtualRange range;
  aigpuPermission permission;
  aigpuPhysicalMemory physical;
} aigpuMappingEdit;

typedef struct {
  size_t address;
  size_t bytes;
  uint64_t allocation_id;
  size_t physical_offset;
  aigpuPermission permission;
} aigpuMappingInfo;

typedef struct {
  size_t reservations;
  size_t reserved_bytes;
  size_t guard_bytes;
  size_t mappings;
  size_t mapped_bytes;
  size_t peak_reserved_bytes;
  size_t peak_mapped_bytes;
  uint64_t successful_edits;
  uint64_t faults;
  uint64_t dropped_faults;
} aigpuSpaceStats;

typedef struct {
  uint64_t sequence;
  uint64_t reservation_id;
  size_t address;
  size_t argument;
  aigpuAccess mode;
  aigpuResult cause;
} aigpuAddressFault;

// Addresses are coordinates in one sparse host-backed space. They cannot
// be dereferenced as pointers. Mapping edits run on the context streams.
// Releasing a range handle does not free the address reservation. Submit
// aigpuCommandVmRelease on the whole reservation to free it explicitly.
aigpuResult aigpuSpaceOptionsInit(aigpuSpaceOptions* options);
aigpuResult aigpuReserveOptionsInit(aigpuReserveOptions* options);
aigpuResult aigpuSpaceCreate(aigpuStream stream, const aigpuSpaceOptions* options,
                             aigpuSpace* space);
aigpuResult aigpuSpaceGetStats(aigpuSpace space, aigpuSpaceStats* stats);
aigpuResult aigpuSpaceReserve(aigpuSpace space, size_t bytes, const aigpuReserveOptions* options,
                              aigpuVirtualRange* range);
aigpuResult aigpuSpaceAllocate(aigpuSpace space, size_t bytes, aigpuPhysicalMemory* memory);
aigpuResult aigpuVirtualSlice(aigpuVirtualRange range, size_t offset, size_t bytes,
                              aigpuVirtualRange* slice);
aigpuResult aigpuPhysicalSlice(aigpuPhysicalMemory memory, size_t offset, size_t bytes,
                               aigpuPhysicalMemory* slice);
aigpuResult aigpuVirtualGetInfo(aigpuVirtualRange range, aigpuVirtualInfo* info);
aigpuResult aigpuPhysicalGetInfo(aigpuPhysicalMemory memory, aigpuPhysicalInfo* info);
aigpuResult aigpuVirtualOverlaps(aigpuVirtualRange a, aigpuVirtualRange b, uint32_t* overlaps);

// Snapshots are immutable and remain usable after the space is released.
// Unmapped intervals have allocation_id zero. Taking faults drains the ring.
aigpuResult aigpuSpaceInspect(aigpuSpace space, aigpuVirtualRange range,
                              aigpuMappings* mappings, size_t* count);
aigpuResult aigpuMappingsGet(aigpuMappings mappings, size_t position, aigpuMappingInfo* info);
aigpuResult aigpuSpaceTakeFaults(aigpuSpace space, aigpuFaults* faults, size_t* count);
aigpuResult aigpuFaultsGet(aigpuFaults faults, size_t position, aigpuAddressFault* fault);

// One edit command applies all changes or none. MAP requires a physical
// handle. All other actions require zero in the physical field. UNMAP
// additionally requires AIGPU_PERMIT_NONE. COMMIT allocates at execution.
aigpuResult aigpuCommandVmEdit(aigpuSpace space, size_t count, const aigpuMappingEdit* changes,
                               aigpuCommand* command);
aigpuResult aigpuCommandVmRelease(aigpuSpace space, aigpuVirtualRange reservation,
                                  aigpuReleaseMode mode, aigpuCommand* command);
aigpuResult aigpuCommandVmFill(aigpuSpace space, aigpuVirtualRange destination, uint8_t value,
                               aigpuCommand* command);
aigpuResult aigpuCommandVmCopy(aigpuSpace space, aigpuVirtualRange destination,
                               aigpuVirtualRange source, aigpuCommand* command);
aigpuResult aigpuCommandVmRead(aigpuSpace space, aigpuBuffer destination,
                               aigpuVirtualRange source, aigpuCommand* command);
aigpuResult aigpuCommandVmWrite(aigpuSpace space, aigpuVirtualRange destination,
                                aigpuBuffer source, aigpuCommand* command);

// The callback sees virtual arguments first, then ordinary buffer uses.
aigpuResult aigpuCommandVmHost(aigpuSpace space, const char* label,
                               size_t virtual_count, const aigpuVirtualUse* ranges,
                               size_t buffer_count, const aigpuUse* buffers,
                               aigpuCallback callback, aigpuCommand* command);

typedef uint32_t aigpuLocation;
enum {
  AIGPU_LOCATION_BACKING = 0,
  AIGPU_LOCATION_POOL = 1
};

typedef uint32_t aigpuPreference;
enum {
  AIGPU_PREFER_AUTOMATIC = 0,
  AIGPU_PREFER_BACKING = 1,
  AIGPU_PREFER_POOL = 2
};

typedef struct {
  size_t struct_size;
  size_t page_size;
  size_t resident_limit;
} aigpuManagedOptions;

typedef struct {
  aigpuPreference preferred;
  uint32_t read_mostly;
  size_t read_ahead;
} aigpuAdvice;

typedef struct {
  size_t offset;
  size_t bytes;
  aigpuLocation location;
  uint32_t dirty;
  aigpuAdvice advice;
  uint64_t last_access;
} aigpuPageInfo;

typedef struct {
  size_t pages;
  size_t resident_pages;
  size_t dirty_pages;
  size_t peak_resident_pages;
  uint64_t page_ins;
  uint64_t writebacks;
  uint64_t evictions;
  uint64_t demand_misses;
  uint64_t demand_hits;
  uint64_t read_ahead_pages;
  uint64_t host_mappings;
  uint32_t mapped;
} aigpuManagedStats;

typedef struct {
  size_t offset;
  size_t bytes;
} aigpuManagedInfo;

// A managed allocation uses a bounded pool cache and anonymous host
// backing. Stats describe the entire allocation. Pages cover the view.
aigpuResult aigpuManagedOptionsInit(aigpuManagedOptions* options);
aigpuResult aigpuManagedAllocate(aigpuStream stream, size_t bytes,
                                 const aigpuManagedOptions* options, aigpuManagedBuffer* buffer);
aigpuResult aigpuManagedSlice(aigpuManagedBuffer buffer, size_t offset, size_t bytes,
                              aigpuManagedBuffer* slice);
aigpuResult aigpuManagedGetInfo(aigpuManagedBuffer buffer, aigpuManagedInfo* info);
aigpuResult aigpuManagedOverlaps(aigpuManagedBuffer a, aigpuManagedBuffer b, uint32_t* overlaps);
aigpuResult aigpuManagedGetStats(aigpuManagedBuffer buffer, aigpuManagedStats* stats);
aigpuResult aigpuManagedPages(aigpuManagedBuffer buffer, aigpuPages* pages, size_t* count);
aigpuResult aigpuPagesGet(aigpuPages pages, size_t position, aigpuPageInfo* info);

// Synchronize previous work before mapping. The mapping excludes managed
// commands on that allocation. Hold a mapping reference while accessing
// its bytes. The final release ends the mapping and invalidates pointers.
aigpuResult aigpuManagedMap(aigpuManagedBuffer buffer, aigpuAccess mode,
                            aigpuHostMapping* mapping);
aigpuResult aigpuHostMappingData(aigpuHostMapping mapping, aigpuArgument* data);

aigpuResult aigpuCommandPrefetch(aigpuManagedBuffer buffer, aigpuLocation target,
                                 aigpuCommand* command);
aigpuResult aigpuCommandAdvise(aigpuManagedBuffer buffer, const aigpuAdvice* advice,
                               aigpuCommand* command);
aigpuResult aigpuCommandFlush(aigpuManagedBuffer buffer, aigpuCommand* command);
aigpuResult aigpuCommandManagedFill(aigpuManagedBuffer buffer, uint8_t value, aigpuCommand* command);
aigpuResult aigpuCommandManagedRead(aigpuBuffer destination, aigpuManagedBuffer source,
                                    aigpuCommand* command);
aigpuResult aigpuCommandManagedWrite(aigpuManagedBuffer destination, aigpuBuffer source,
                                     aigpuCommand* command);

// Argument zero contains managed bytes followed by the ordinary uses.
aigpuResult aigpuCommandManagedHost(aigpuManagedBuffer buffer, aigpuAccess mode,
                                    const char* label, size_t count, const aigpuUse* uses,
                                    aigpuCallback callback, aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif

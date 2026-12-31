// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_DRM_CLIENT_H
#define AIGPU_B2_DRM_CLIENT_H

#include <aigpu.h>
#include <aigpu/health.h>
#include <aigpu/service.h>

#ifdef __cplusplus
extern "C" {
#endif

// Optional libaigpu_drm.so includes the host runtime. Use one runtime
// library per process. All handles use aigpuRetain and aigpuRelease.
// No hardware probing. Each board is a separate in-memory PCI model.
#define AIGPU_DRM_API_VERSION 1U

typedef aigpuHandle aigpuDrmBoard;
typedef aigpuHandle aigpuDrmFile;
typedef aigpuHandle aigpuDrmLease;
typedef aigpuHandle aigpuDrmRegion;
typedef aigpuHandle aigpuDrmBridge;

enum {
  AIGPU_TYPE_DRM_BOARD = 100,
  AIGPU_TYPE_DRM_FILE = 101,
  AIGPU_TYPE_DRM_LEASE = 102,
  AIGPU_TYPE_DRM_REGION = 103,
  AIGPU_TYPE_DRM_BRIDGE = 104
};

enum {
  AIGPU_DRM_DRAIN,
  AIGPU_DRM_RESET,
  AIGPU_DRM_RESUME
};

enum {
  AIGPU_DRM_FAULT_MANUAL,
  AIGPU_DRM_FAULT_SYSTEM,
  AIGPU_DRM_FAULT_LOCAL,
  AIGPU_DRM_FAULT_PREFER_SYSTEM,
  AIGPU_DRM_FAULT_PREFER_LOCAL,
  AIGPU_DRM_FAULT_WORKING_SET
};

typedef struct {
  int32_t driver_errno;
  uint64_t completed;
  uint64_t guard;
} aigpuDrmFailure;

typedef struct {
  uint64_t leases;
  uint64_t objects;
  uint64_t mappings;
  uint64_t queues;
  uint64_t errors;
  int32_t last_error;
} aigpuDrmCleanup;

typedef struct {
  uint64_t host_read_bytes;
  uint64_t host_written_bytes;
  uint64_t resolved_system;
  uint64_t resolved_local;
  uint64_t fallbacks;
  uint64_t programs;
  uint64_t failures;
  uint64_t sweeps;
  uint64_t attempts;
  uint64_t retired;
} aigpuDrmStatistics;

typedef struct {
  uint64_t begin;
  uint64_t end;
  uint64_t alignment;
  uint64_t before;
  uint64_t after;
  uint32_t high;
} aigpuDrmWindow;

typedef struct {
  struct drm_aigpu_bo object;
  size_t offset;
  size_t bytes;
  uint64_t address; // zero for direct
  aigpuAccess mode;
} aigpuDrmView;

enum {
  AIGPU_DRM_OVERLAPS = 1,
  AIGPU_DRM_CONTAINS = 2,
  AIGPU_DRM_CONTAINED = 4
};

uint32_t aigpuDrmApiVersion(void);
// Per-thread negative errno and confirmed prefix from the last
// synchronous driver exception. Other DRM results clear these fields.
// The returned pointer remains valid while the thread and DSO live.
const aigpuDrmFailure* aigpuDrmLastFailure(void);

aigpuResult aigpuDrmBoardCreate(const struct drm_aigpu_resources* resources, uint32_t vectors,
                                const struct drm_aigpu_limits* sensors, aigpuDrmBoard* board);
aigpuResult aigpuDrmBoardOpen(aigpuDrmBoard board, uint32_t uid, uint32_t administrator,
                              aigpuDrmFile* file);
aigpuResult aigpuDrmBoardPublish(aigpuDrmBoard board, const struct drm_aigpu_sample* sample);
aigpuResult aigpuDrmBoardAudit(aigpuDrmBoard board);
aigpuResult aigpuDrmBoardUnplug(aigpuDrmBoard board);

aigpuResult aigpuDrmFileSnapshot(aigpuDrmFile file, struct ag_snapshot* inventory);
aigpuResult aigpuDrmFileEvents(aigpuDrmFile file, uint64_t after, struct ag_event_batch* batch);
aigpuResult aigpuDrmFileAcknowledge(aigpuDrmFile file, uint64_t through);
aigpuResult aigpuDrmFileConfigure(aigpuDrmFile file, uint64_t revision, size_t count,
                                  const struct drm_aigpu_slice_spec* slices, uint64_t* next);
aigpuResult aigpuDrmFileControl(aigpuDrmFile file, uint64_t revision, uint32_t index,
                                uint32_t operation, struct drm_aigpu_slice* slice);
aigpuResult aigpuDrmFileHealth(aigpuDrmFile file, struct drm_aigpu_health* health);
aigpuResult aigpuDrmFileRecover(aigpuDrmFile file, const struct drm_aigpu_health* snapshot,
                                const struct drm_aigpu_quarantine* clear, uint64_t* generation);
aigpuResult aigpuDrmFileCleanup(aigpuDrmFile file, aigpuDrmCleanup* stats);

aigpuResult aigpuDrmLeaseCreate(aigpuDrmFile file, const struct ag_placement* placement,
                                uint32_t policy, aigpuDrmLease* lease);
aigpuResult aigpuDrmLeaseInfo(aigpuDrmLease lease, struct drm_aigpu_context* info);
aigpuResult aigpuDrmLeaseMemory(aigpuDrmLease lease, struct drm_aigpu_memory* memory);
aigpuResult aigpuDrmLeaseMappings(aigpuDrmLease lease, struct ag_vm_snapshot* snapshot);
aigpuResult aigpuDrmLeaseStatistics(aigpuDrmLease lease, aigpuDrmStatistics* stats);
aigpuResult aigpuDrmLeasePolicy(aigpuDrmLease lease, uint32_t* policy);
aigpuResult aigpuDrmLeaseSetPolicy(aigpuDrmLease lease, uint32_t policy);
// A zero ticket denotes no pending fault.
aigpuResult aigpuDrmLeaseFault(aigpuDrmLease lease, struct drm_aigpu_fault* receipt);
aigpuResult aigpuDrmLeaseResolve(aigpuDrmLease lease, const struct drm_aigpu_fault* receipt,
                                 uint32_t domain);
aigpuResult aigpuDrmLeaseCancel(aigpuDrmLease lease, const struct drm_aigpu_fault* receipt);
aigpuResult aigpuDrmLeaseOwns(aigpuDrmLease lease, aigpuDrmRegion region, uint32_t* owns);

// Use DRM_AIGPU_DOMAIN_* for allocation and residency and AIGPU_READ
// or AIGPU_READ_WRITE for mappings. A region owns its lease and mapping.
aigpuResult aigpuDrmAllocate(aigpuDrmLease lease, size_t bytes, uint32_t domain, aigpuDrmRegion* region);
aigpuResult aigpuDrmRegionSlice(aigpuDrmRegion region, size_t offset, size_t bytes,
                                aigpuDrmRegion* slice);
aigpuResult aigpuDrmRegionInfo(aigpuDrmRegion region, aigpuDrmView* info);
aigpuResult aigpuDrmRegionRelation(aigpuDrmRegion left, aigpuDrmRegion right, uint32_t* relation);
aigpuResult aigpuDrmWindowInit(aigpuDrmWindow* window);
aigpuResult aigpuDrmRegionMap(aigpuDrmRegion whole, aigpuAccess mode, const aigpuDrmWindow* window,
                              aigpuDrmRegion* mapped);
aigpuResult aigpuDrmRegionProtect(aigpuDrmRegion mapped, aigpuAccess mode);
aigpuResult aigpuDrmRegionSeal(aigpuDrmRegion whole);

// A nonzero guard compares the backing data version. Transfer sizes
// must equal the region length. Use a slice for a smaller transfer.
// Read and inspect leave the output untouched on failure. Writes can
// retire a prefix. Inspect neither takes faults nor updates statistics.
aigpuResult aigpuDrmRegionRead(aigpuDrmRegion region, void* destination, size_t bytes, uint64_t guard);
aigpuResult aigpuDrmRegionInspect(aigpuDrmRegion region, void* destination, size_t bytes, uint64_t guard);
aigpuResult aigpuDrmRegionWrite(aigpuDrmRegion region, const void* source, size_t bytes, uint64_t guard);
aigpuResult aigpuDrmRegionFill(aigpuDrmRegion region, const void* pattern, size_t width, uint64_t guard);
aigpuResult aigpuDrmRegionPrefetch(aigpuDrmRegion region, uint32_t domain);
aigpuResult aigpuDrmRegionDiscard(aigpuDrmRegion region, uint64_t guard);

#ifdef __cplusplus
}
#endif
#endif

// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_DRM_PROGRAM_H
#define AIGPU_B2_DRM_PROGRAM_H

#include <aigpu/drm_policy.h>
#include <aigpu/graph.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuDrmProgram;
typedef aigpuHandle aigpuDrmReport;
typedef aigpuHandle aigpuDrmMove;
typedef aigpuHandle aigpuDrmBatches;
typedef aigpuHandle aigpuDrmBatchReport;

enum {
  AIGPU_TYPE_DRM_PROGRAM = 107,
  AIGPU_TYPE_DRM_REPORT = 108,
  AIGPU_TYPE_DRM_MOVE = 109,
  AIGPU_TYPE_DRM_BATCHES = 110,
  AIGPU_TYPE_DRM_BATCH_REPORT = 111
};

enum {
  AIGPU_DRM_EXPECT,
  AIGPU_DRM_COPY,
  AIGPU_DRM_BLIT,
  AIGPU_DRM_FILL64,
  AIGPU_DRM_SIGNAL,
  AIGPU_DRM_WAIT,
  AIGPU_DRM_FENCE
};

enum {
  AIGPU_DRM_EQUAL,
  AIGPU_DRM_AT_LEAST,
  AIGPU_DRM_GREATER,
  AIGPU_DRM_DIFFERENT
};

enum {
  AIGPU_DRM_SCOPE_DMA,
  AIGPU_DRM_SCOPE_GPU
};

// Zero all unused fields. Lanes are physical queue bit indices.
// EXPECT checks source's backing version in value with lane zero.
// COPY uses destination and source. BLIT also requires the box
// fields below. FILL64 and SIGNAL use destination and value.
// WAIT uses source, value and comparison. FENCE uses scope.
typedef struct {
  uint32_t operation;
  uint32_t lane;
  aigpuDrmRegion destination;
  aigpuDrmRegion source;
  uint64_t value;
  uint32_t comparison;
  uint32_t scope;
  size_t dst_row;
  size_t dst_plane;
  size_t src_row;
  size_t src_plane;
  size_t row_bytes;
  uint32_t rows;
  uint32_t planes;
} aigpuDrmInstruction;

typedef struct {
  uint32_t sweeps;
  uint32_t faults;
  uint64_t cookie;
} aigpuDrmBudget;

typedef struct {
  uint64_t read_bytes;
  uint64_t written_bytes;
  uint32_t wire_bytes;
  uint32_t padded_bytes;
  uint32_t commands;
  uint32_t submissions;
  uint64_t lanes;
} aigpuDrmCost;

typedef struct {
  int32_t status;
  uint32_t sweeps;
  uint32_t faults;
  uint64_t revision;
  uint64_t attempts;
  uint64_t completed;
  uint64_t read_bytes;
  uint64_t written_bytes;
  size_t lanes;
} aigpuDrmReportInfo;

typedef struct {
  uint32_t lane;
  uint32_t commands;
  uint64_t attempts;
  uint64_t completed;
  uint64_t waits;
  uint64_t misses;
  uint64_t read_bytes;
  uint64_t written_bytes;
  int32_t error;
  uint32_t has_head;
  struct drm_aigpu_inspect head;
} aigpuDrmLane;

typedef struct {
  uint32_t pages;
  uint32_t bytes;
  uint32_t commands;
} aigpuDrmPacketLimits;

typedef struct {
  size_t payload_bytes;
  size_t queue_read_bytes;
  size_t page_references;
  uint32_t peak_pages;
  uint32_t copies;
  uint32_t signals;
  uint32_t commands;
  uint32_t reverse;
} aigpuDrmMoveCost;

typedef struct {
  uint32_t signal;
  size_t destination_offset;
  size_t source_offset;
  size_t bytes;
  uint32_t source_pages;
  uint32_t destination_pages;
  uint32_t shared_pages;
  uint32_t pages;
} aigpuDrmPacket;

typedef struct {
  int32_t status;
  size_t programs;
  size_t complete;
  size_t retired;
  uint64_t service_count;
  uint64_t read_bytes;
  uint64_t written_bytes;
  size_t reports;
} aigpuDrmBatchInfo;

// A successful Run publishes an immutable report even on partial
// dispatch. Call ReportCheck or inspect the status field for execution
// success. NULL budgets use the library defaults.
aigpuResult aigpuDrmProgramCreate(aigpuDrmLease lease, size_t count,
                                  const aigpuDrmInstruction* instructions, aigpuDrmProgram* program);
aigpuResult aigpuDrmProgramCost(aigpuDrmProgram program, aigpuDrmCost* cost);
aigpuResult aigpuDrmProgramRun(aigpuDrmProgram program, const aigpuDrmBudget* budget,
                               aigpuDrmReport* report);
aigpuResult aigpuDrmReportCheck(aigpuDrmReport report);
aigpuResult aigpuDrmReportGet(aigpuDrmReport report, aigpuDrmReportInfo* info);
aigpuResult aigpuDrmReportLane(aigpuDrmReport report, size_t index, aigpuDrmLane* lane);

// Plan COPY, BLIT or FILL64 as a page-bounded move. Leave lane
// zero until creating batches. A NULL limits pointer selects defaults.
aigpuResult aigpuDrmMoveCreate(const aigpuDrmInstruction* operation, const aigpuDrmPacketLimits* limits,
                               aigpuDrmMove* move);
aigpuResult aigpuDrmMoveGet(aigpuDrmMove move, aigpuDrmMoveCost* cost);
aigpuResult aigpuDrmMovePacket(aigpuDrmMove move, size_t index, aigpuDrmPacket* packet);
aigpuResult aigpuDrmMoveBatches(aigpuDrmMove move, uint32_t lane, uint32_t packets,
                                aigpuDrmBatches* batches);
aigpuResult aigpuDrmBatchesCost(aigpuDrmBatches batches, aigpuDrmCost* cost);
aigpuResult aigpuDrmBatchesSize(aigpuDrmBatches batches, size_t* count);
aigpuResult aigpuDrmBatchesAt(aigpuDrmBatches batches, size_t index, aigpuDrmProgram* program);
aigpuResult aigpuDrmBatchesRun(aigpuDrmBatches batches, const aigpuDrmBudget* budget,
                               aigpuDrmBatchReport* report);
aigpuResult aigpuDrmBatchCheck(aigpuDrmBatchReport report);
aigpuResult aigpuDrmBatchGet(aigpuDrmBatchReport report, aigpuDrmBatchInfo* info);
aigpuResult aigpuDrmBatchAt(aigpuDrmBatchReport report, size_t index, aigpuDrmReport* program_report);

// Commands use the existing host streams and graph APIs in this DSO.
// Their version guards compare at dispatch. A bridge retains its lease.
aigpuResult aigpuDrmBridgeCreate(aigpuStream stream, aigpuDrmLease lease, aigpuDrmBridge* bridge);
aigpuResult aigpuDrmBatchesCompile(aigpuDrmBatches batches, aigpuDrmBridge bridge,
                                   const aigpuDrmBudget* budget, aigpuGraphExec* graph);
aigpuResult aigpuDrmCommandExecute(aigpuDrmBridge bridge, aigpuDrmProgram program,
                                   const aigpuDrmBudget* budget, aigpuCommand* command);
aigpuResult aigpuDrmCommandUpload(aigpuDrmBridge bridge, aigpuDrmRegion destination,
                                  aigpuBuffer source, uint64_t guard, aigpuCommand* command);
aigpuResult aigpuDrmCommandDownload(aigpuDrmBridge bridge, aigpuBuffer destination,
                                    aigpuDrmRegion source, uint64_t guard, aigpuCommand* command);
aigpuResult aigpuDrmCommandFill(aigpuDrmBridge bridge, aigpuDrmRegion destination,
                                const void* pattern, size_t width, uint64_t guard, uint32_t paged,
                                aigpuCommand* command);
aigpuResult aigpuDrmCommandPrefetch(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                    uint32_t domain, aigpuCommand* command);
aigpuResult aigpuDrmCommandDiscard(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                   uint64_t guard, aigpuCommand* command);
aigpuResult aigpuDrmCommandAdvise(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                  const struct drm_aigpu_advice* advice, uint64_t guard,
                                  aigpuCommand* command);
aigpuResult aigpuDrmCommandEvict(aigpuDrmBridge bridge, aigpuDrmRegion region,
                                 uint64_t guard, aigpuCommand* command);
aigpuResult aigpuDrmCommandTrim(aigpuDrmBridge bridge, const struct drm_aigpu_pressure* pressure,
                                aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif

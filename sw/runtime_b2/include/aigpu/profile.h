// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_PROFILE_H
#define AIGPU_B2_PROFILE_H

#include <aigpu.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
  uint64_t minimum_ns;
  uint64_t median_ns;
  uint64_t p95_ns;
  uint64_t p99_ns;
  uint64_t maximum_ns;
} aigpuLatency;

typedef struct {
  size_t commands;
  size_t started;
  size_t succeeded;
  size_t failed;
  size_t skipped;
  size_t cancelled;
  size_t peak_concurrency;
  uint64_t first_queued_ns;
  uint64_t last_finished_ns;
  uint64_t elapsed_ns;
  uint64_t work_ns;
  uint64_t occupied_ns;
  uint64_t parallel_ns;
  uint64_t declared_read_bytes;
  uint64_t declared_write_bytes;
  uint64_t dependencies;
  uint64_t hazards;
  aigpuLatency queue_wait;
  aigpuLatency execution;
  aigpuLatency response;
} aigpuTimelineStats;

// Drain completed records into one immutable snapshot. Configure a nonzero
// trace_capacity before submitting work. Overflow drops the oldest records.
// AIGPU_BUSY means the context has no buffered records to take.
// Query records by zero-based position in job order. Missing aggregate keys
// return AIGPU_OUT_OF_RANGE. Kind and label keys match profile strings.
aigpuResult aigpuContextTakeTrace(aigpuContext context, aigpuTrace* trace);
aigpuResult aigpuTraceRecord(aigpuTrace trace, size_t position, aigpuProfile* record);
aigpuResult aigpuTraceStats(aigpuTrace trace, aigpuTimelineStats* stats);
aigpuResult aigpuTraceStreamStats(aigpuTrace trace, uint64_t stream, aigpuTimelineStats* stats);
aigpuResult aigpuTraceWorkerStats(aigpuTrace trace, uint32_t worker, aigpuTimelineStats* stats);
aigpuResult aigpuTraceKindStats(aigpuTrace trace, const char* kind, aigpuTimelineStats* stats);
aigpuResult aigpuTraceLabelStats(aigpuTrace trace, const char* label, aigpuTimelineStats* stats);
aigpuResult aigpuTraceJson(aigpuTrace trace, char* destination, size_t capacity, size_t* bytes);

#ifdef __cplusplus
}
#endif
#endif

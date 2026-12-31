// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CCL_TRANSPORT_H
#define AIGPU_CCL_TRANSPORT_H

#include <aigpu/ccl.h>

#ifdef __cplusplus
extern "C" {
#endif

// Optional Linux extension in libaigpu_ccl_dist.so. Use this library
// for the entire handle lifetime, including topology and plan creation.
#define AIGPU_CCL_TRANSPORT_VERSION 1u
#define AIGPU_CCL_MAX_WORKER_ARGS 4096u
#define AIGPU_CCL_MAX_WORKER_BYTES (1024u * 1024u)
#define AIGPU_CCL_MAX_TIMEOUT_MS 86400000u

typedef aigpuCclHandle aigpuCclWorld;
typedef aigpuCclHandle aigpuCclComm;
typedef aigpuCclHandle aigpuCclProgram;
typedef aigpuCclHandle aigpuCclRecords;
typedef aigpuCclHandle aigpuCclJob;

typedef struct {
  size_t struct_size;
  size_t packet_bytes;
  size_t agreement_bytes;
  size_t metadata_bytes;
  size_t gathered_bytes;
} aigpuCclLimits;

typedef struct {
  uint64_t tag;
  uint64_t timeout_ms;
} aigpuCclCall;

typedef struct {
  uint32_t rank;
  uint32_t size;
  uint64_t epoch;
  aigpuCclLimits limits;
} aigpuCclCommInfo;

typedef struct {
  uint64_t completed;
  uint32_t active;
  uint32_t aborted;
} aigpuCclProgress;

typedef struct {
  uint64_t sent_frames;
  uint64_t received_frames;
  uint64_t sent_bytes;
  uint64_t received_bytes;
  uint64_t sent_payload;
  uint64_t received_payload;
  uint64_t send_waits;
  uint64_t receive_waits;
} aigpuCclTraffic;

typedef struct {
  uint64_t epoch;
  uint64_t sequence;
  uint64_t tag;
  uint64_t elapsed_ns;
  aigpuCclTraffic traffic;
} aigpuCclReport;

// The output owns one reference to child when size > 0. A caller
// participating without a color gets child = 0 and size = 0.
typedef struct {
  aigpuCclComm child;
  uint32_t size;
  uint32_t members[AIGPU_CCL_MAX_RANKS];
  aigpuCclReport report;
} aigpuCclSubgroup;

typedef struct {
  uint32_t size;
  size_t lengths[AIGPU_CCL_MAX_RANKS];
  aigpuCclReport report;
} aigpuCclDirectory;

typedef struct {
  uint32_t size;
  size_t agreement_bytes;
  size_t largest_packet;
} aigpuCclProgramInfo;

typedef struct {
  size_t local_saturated;
  aigpuCclStatistics global;
  aigpuCclReport report;
} aigpuCclOutcome;

uint32_t aigpuCclTransportVersion(void);
aigpuCclStatus aigpuCclDefaultLimits(aigpuCclLimits* limits);
aigpuCclStatus aigpuCclDefaultCall(aigpuCclCall* call);

// Create a local mesh for independent host threads. Each lookup
// retains an alias of one ordered rank. Release the world after
// extracting every rank, so closure of a rank can notify its peers.
aigpuCclStatus aigpuCclOpenLocal(uint32_t size, uint64_t epoch, const aigpuCclLimits* limits,
                                 size_t socket_bytes, aigpuCclWorld* world);
aigpuCclStatus aigpuCclLocalRank(aigpuCclWorld world, uint32_t rank, aigpuCclComm* comm);

// Borrow a full row of connected AF_UNIX stream descriptors with -1
// at the local index. On success the caller closes the originals.
aigpuCclStatus aigpuCclAttach(uint32_t rank, const int* descriptors, size_t size,
                              uint64_t epoch, const aigpuCclLimits* limits, aigpuCclComm* comm);
aigpuCclStatus aigpuCclGetComm(aigpuCclComm comm, aigpuCclCommInfo* info);
aigpuCclStatus aigpuCclGetProgress(aigpuCclComm comm, aigpuCclProgress* progress);
aigpuCclStatus aigpuCclAbort(aigpuCclComm comm);

// A NULL call selects tag 0 and a 30 s timeout. All members submit
// matching operations and tags in sequence order. Exactly one call
// may be active on a rank. Report pointers are optional. Aborting
// interrupts socket waits. A failed transaction requires a new group.
aigpuCclStatus aigpuCclBarrier(aigpuCclComm comm, const aigpuCclCall* call,
                               aigpuCclReport* report);
aigpuCclStatus aigpuCclSplit(aigpuCclComm comm, uint64_t epoch, const uint32_t* color,
                             uint32_t key, const aigpuCclCall* call, aigpuCclSubgroup* subgroup);

// Gather possibly empty binary records. Read the directory first,
// then supply the exact extent for each rank. Release records when done.
aigpuCclStatus aigpuCclGatherRecords(aigpuCclComm comm, const void* input, size_t bytes,
                                     const aigpuCclCall* call, aigpuCclRecords* records);
aigpuCclStatus aigpuCclGetDirectory(aigpuCclRecords records, aigpuCclDirectory* directory);
aigpuCclStatus aigpuCclReadRecord(aigpuCclRecords records, uint32_t rank, void* output,
                                  size_t bytes);

// Supply exactly size entries for lengths or destinations, and
// size*size entries for the source-major all-to-all matrix. Destinations
// may alias matrix. The optional report must be separate from all data.
aigpuCclStatus aigpuCclLengths(aigpuCclComm comm, size_t local, const aigpuCclCall* call,
                               size_t* lengths, size_t count, aigpuCclReport* report);
aigpuCclStatus aigpuCclCounts(aigpuCclComm comm, const size_t* destinations, size_t count,
                              const aigpuCclCall* call, size_t* matrix, size_t entries,
                              aigpuCclReport* report);

// Prepare an immutable manifest. Zero max_bytes selects the default
// agreement budget. The program retains the plan. For execution pass
// precisely this rank's input and output sizes, including zeros.
// The payloads may alias each other but not the optional outcome.
// Local buffer validation precedes sequence reservation. Failed calls
// do not modify output or outcome. There is no distributed rollback.
aigpuCclStatus aigpuCclPrepare(aigpuCclPlan plan, size_t max_bytes, aigpuCclProgram* program);
aigpuCclStatus aigpuCclGetProgram(aigpuCclProgram program, aigpuCclProgramInfo* info);
aigpuCclStatus aigpuCclExecuteRank(aigpuCclComm comm, aigpuCclProgram program,
                                   const aigpuCclBinding* binding, const aigpuCclCall* call,
                                   aigpuCclOutcome* outcome);

// Launch uses absolute executable paths without a shell or PATH search.
// Strings are NUL terminated. Argument counts exclude the executable
// and automatic startup record. NULL directory inherits the parent's cwd.
typedef struct {
  const char* executable;
  const char* const* arguments;
  size_t argument_count;
  const char* directory;
} aigpuCclWorker;

typedef uint32_t aigpuCclStop;
enum {
  AIGPU_CCL_COMPLETE = 0,
  AIGPU_CCL_WORKER_FAILURE = 1,
  AIGPU_CCL_JOB_TIMEOUT = 2,
  AIGPU_CCL_CANCELLED = 3
};

typedef struct {
  uint32_t rank;
  int32_t pid;
  int32_t code;
  int32_t signal_number;
} aigpuCclExit;

typedef struct {
  aigpuCclStop reason;
  uint32_t size;
  uint64_t elapsed_ns;
  aigpuCclExit workers[AIGPU_CCL_MAX_RANKS];
} aigpuCclJobReport;

// The caller must own child reaping. Consume the final positional
// startup argument exactly once in each trusted child. A successful
// Join closes the inherited socket row. The last reference to a live
// job kills and reaps its remaining direct children.
aigpuCclStatus aigpuCclLaunch(uint64_t epoch, const aigpuCclWorker* workers, size_t count,
                              size_t socket_bytes, aigpuCclJob* job);
aigpuCclStatus aigpuCclJoin(const char* startup, const aigpuCclLimits* limits, aigpuCclComm* comm);
aigpuCclStatus aigpuCclCancelJob(aigpuCclJob job);

// Wait for exit or terminate remaining children after a failure,
// cancellation or timeout. Reaping can outlast timeout_ms and grace_ms.
// Success of this API call means the report is valid. Check reason
// for AIGPU_CCL_COMPLETE before accepting the job.
aigpuCclStatus aigpuCclWaitJob(aigpuCclJob job, uint64_t timeout_ms, uint64_t grace_ms,
                               aigpuCclJobReport* report);

#ifdef __cplusplus
}
#endif
#endif

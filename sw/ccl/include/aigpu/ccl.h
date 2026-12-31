// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CCL_H
#define AIGPU_CCL_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AIGPU_CCL_API_VERSION 1u
#define AIGPU_CCL_MAX_RANKS 128u
#define AIGPU_CCL_MAX_DIMENSIONS 8u
#define AIGPU_CCL_EVERY_RANK UINT32_MAX
#define AIGPU_CCL_REASON_CAPACITY 256u

typedef uint32_t aigpuCclStatus;
enum {
  AIGPU_CCL_OK = 0,
  AIGPU_CCL_INVALID_ARGUMENT = 1,
  AIGPU_CCL_INVALID_RANK = 2,
  AIGPU_CCL_INVALID_SHAPE = 3,
  AIGPU_CCL_OVERFLOW = 4,
  AIGPU_CCL_UNSUPPORTED = 5,
  AIGPU_CCL_RESOURCE_LIMIT = 6,
  AIGPU_CCL_DISCONNECTED = 7,
  AIGPU_CCL_NON_FINITE = 8,
  AIGPU_CCL_INVALID_ORDER = 9,
  AIGPU_CCL_CORRUPT_MESSAGE = 10,
  AIGPU_CCL_TRANSPORT_ERROR = 11,
  AIGPU_CCL_TIMEOUT = 12,
  AIGPU_CCL_ABORTED = 13,
  AIGPU_CCL_INTERNAL_ERROR = 14,
  AIGPU_CCL_INVALID_HANDLE = 15,
  AIGPU_CCL_NO_MEMORY = 16
};

typedef uint32_t aigpuCclType;
enum {
  AIGPU_CCL_F32 = 0,
  AIGPU_CCL_F16 = 1,
  AIGPU_CCL_BF16 = 2,
  AIGPU_CCL_E4M3FN = 3,
  AIGPU_CCL_E5M2 = 4,
  AIGPU_CCL_I8 = 5
};

typedef uint32_t aigpuCclReduction;
enum {
  AIGPU_CCL_SUM = 0,
  AIGPU_CCL_PRODUCT = 1,
  AIGPU_CCL_MINIMUM = 2,
  AIGPU_CCL_MAXIMUM = 3,
  AIGPU_CCL_MEAN = 4
};

typedef uint32_t aigpuCclOverflow;
enum {
  AIGPU_CCL_SATURATE = 0,
  AIGPU_CCL_REJECT = 1
};

typedef uint32_t aigpuCclOperation;
enum {
  AIGPU_CCL_ALL_REDUCE = 0,
  AIGPU_CCL_REDUCE = 1,
  AIGPU_CCL_BROADCAST = 2,
  AIGPU_CCL_REDUCE_SCATTER = 3,
  AIGPU_CCL_ALL_GATHER = 4,
  AIGPU_CCL_ALL_TO_ALL = 5,
  AIGPU_CCL_SCATTER = 6,
  AIGPU_CCL_GATHER = 7,
  AIGPU_CCL_SEND_RECEIVE = 8
};

typedef uint32_t aigpuCclAlgorithm;
enum {
  AIGPU_CCL_AUTOMATIC = 0,
  AIGPU_CCL_RING = 1,
  AIGPU_CCL_DOUBLE_TREE = 2,
  AIGPU_CCL_HIERARCHICAL = 3,
  AIGPU_CCL_PAIRWISE = 4
};

typedef uint32_t aigpuCclFabric;
enum {
  AIGPU_CCL_LOCAL = 0,
  AIGPU_CCL_D2D = 1,
  AIGPU_CCL_PCIE = 2,
  AIGPU_CCL_NETWORK = 3
};

typedef uint32_t aigpuCclDirection;
enum {
  AIGPU_CCL_FINISH = 0,
  AIGPU_CCL_SEND = 1,
  AIGPU_CCL_RECEIVE = 2
};

typedef uint32_t aigpuCclAction;
enum {
  AIGPU_CCL_COMBINE = 0,
  AIGPU_CCL_COPY = 1
};

// The API returns one owning reference to a nonzero handle. Retain a
// reference before handing ownership to another thread. The CCL and
// runtime libraries have independent handle spaces.
typedef uint64_t aigpuCclHandle;
typedef aigpuCclHandle aigpuCclTopology;
typedef aigpuCclHandle aigpuCclPlan;
typedef aigpuCclHandle aigpuCclParticipant;

uint32_t aigpuCclVersion(void);
const char* aigpuCclStatusName(aigpuCclStatus status);
// Valid on the calling thread until its next status-returning API call.
const char* aigpuCclLastError(void);
aigpuCclStatus aigpuCclRetain(aigpuCclHandle object);
aigpuCclStatus aigpuCclRelease(aigpuCclHandle object);

typedef struct {
  uint32_t host;
  uint32_t device;
  uint32_t die;
  uint32_t partition;
} aigpuCclEndpoint;

typedef struct {
  aigpuCclFabric fabric;
  uint32_t latency_ns;
  uint32_t bytes_per_us;
} aigpuCclProfile;

typedef struct {
  uint32_t source;
  uint32_t destination;
  aigpuCclProfile profile;
  uint32_t port;
  uint32_t contention;
} aigpuCclLink;

typedef struct {
  uint32_t ranks;
  uint32_t links;
  uint32_t groups;
} aigpuCclTopologyInfo;

// All array arguments are borrowed for a single call. Links are
// directed and sorted by source, destination and port on construction.
aigpuCclStatus aigpuCclCreateTopology(const aigpuCclEndpoint* endpoints, size_t ranks,
                                      const aigpuCclLink* links, size_t count,
                                      aigpuCclTopology* topology);
aigpuCclStatus aigpuCclCreateUniform(uint32_t ranks, const aigpuCclProfile* profile,
                                     aigpuCclTopology* topology);
aigpuCclStatus aigpuCclCreateGrouped(const uint32_t* dies_per_device, size_t devices,
                                     const aigpuCclProfile* intra, const aigpuCclProfile* inter,
                                     aigpuCclTopology* topology);
aigpuCclStatus aigpuCclSubset(aigpuCclTopology parent, const uint32_t* ranks, size_t count,
                              aigpuCclTopology* topology);
aigpuCclStatus aigpuCclGetTopology(aigpuCclTopology topology, aigpuCclTopologyInfo* info);
aigpuCclStatus aigpuCclGetEndpoint(aigpuCclTopology topology, uint32_t rank,
                                   aigpuCclEndpoint* endpoint);
aigpuCclStatus aigpuCclGetRank(aigpuCclTopology topology, const aigpuCclEndpoint* endpoint,
                               uint32_t* rank);
aigpuCclStatus aigpuCclGetLink(aigpuCclTopology topology, size_t index, aigpuCclLink* link);

// A whole tensor uses axis zero and no lengths. For gather and
// scatter operations shape describes the unsplit tensor. Optional
// lengths specify each rank's share of the selected axis. All-to-all
// uses zero as its axis extent and a source-major matrix of lengths.
// Zero-initialize the request, including unused shape entries, then
// set struct_size, operation, type, dimensions, shape and other fields.
typedef struct {
  size_t struct_size;
  aigpuCclOperation operation;
  aigpuCclType type;
  aigpuCclReduction reduction;
  aigpuCclOverflow overflow;
  uint32_t root;
  uint32_t destination;
  uint32_t dimensions;
  uint32_t axis;
  size_t shape[AIGPU_CCL_MAX_DIMENSIONS];
  const size_t* lengths;
  size_t length_count;
} aigpuCclRequest;

typedef struct {
  size_t struct_size;
  aigpuCclAlgorithm algorithm;
  uint32_t reserved;
  size_t packet_bytes;
  size_t segment_limit;
  size_t transfer_limit;
  size_t rank_bytes;
  size_t total_bytes;
} aigpuCclOptions;

typedef struct {
  size_t rounds;
  size_t transfers;
  size_t segments;
  size_t workspace_bytes;
  size_t largest_workspace_bytes;
  uint64_t payload_bytes;
  uint64_t routed_bytes;
  uint64_t estimated_ns;
} aigpuCclEstimate;

typedef struct {
  uint32_t ranks;
  uint32_t candidates;
  aigpuCclAlgorithm algorithm;
  aigpuCclOperation operation;
  aigpuCclType type;
  aigpuCclReduction reduction;
  aigpuCclOverflow overflow;
  uint32_t links;
  aigpuCclEstimate estimate;
} aigpuCclPlanInfo;

typedef struct {
  uint32_t dimensions;
  uint32_t contiguous;
  size_t shape[AIGPU_CCL_MAX_DIMENSIONS];
  size_t bytes;
  size_t row_stride;
  size_t regions;
} aigpuCclTensorInfo;

typedef struct {
  aigpuCclTensorInfo input;
  aigpuCclTensorInfo output;
  size_t workspace_bytes;
  size_t sends;
  size_t receives;
  size_t combines;
  uint64_t sent_bytes;
  uint64_t received_bytes;
} aigpuCclRankInfo;

typedef struct {
  aigpuCclAlgorithm algorithm;
  uint32_t feasible;
  aigpuCclEstimate estimate;
  char rejection[AIGPU_CCL_REASON_CAPACITY];
} aigpuCclCandidate;

typedef struct {
  size_t transfers;
  uint64_t bytes;
  uint64_t busy_ns;
} aigpuCclLinkStats;

typedef struct {
  uint64_t latency_ns;
  uint64_t estimated_ns;
  uint32_t bottleneck_bytes_per_us;
  uint32_t hops;
  uint32_t links[AIGPU_CCL_MAX_RANKS];
} aigpuCclRoute;

typedef struct {
  size_t first;
  size_t count;
  uint64_t payload_bytes;
  uint64_t estimated_ns;
} aigpuCclRound;

typedef struct {
  uint32_t source;
  uint32_t destination;
  size_t input_offset;
  size_t output_offset;
  size_t elements;
  size_t block;
  size_t stripe;
  size_t wire_bytes;
} aigpuCclSegment;

typedef struct {
  size_t round;
  size_t segment;
  uint32_t source;
  uint32_t destination;
  aigpuCclAction action;
} aigpuCclTransfer;

// A NULL options argument selects defaults. Once compiled, the plan
// owns the topology and all partition lengths and can be run concurrently.
aigpuCclStatus aigpuCclDefaultOptions(aigpuCclOptions* options);
aigpuCclStatus aigpuCclCompile(aigpuCclTopology topology, const aigpuCclRequest* request,
                               const aigpuCclOptions* options, aigpuCclPlan* plan);
aigpuCclStatus aigpuCclGetPlan(aigpuCclPlan plan, aigpuCclPlanInfo* info);
aigpuCclStatus aigpuCclGetRankInfo(aigpuCclPlan plan, uint32_t rank, aigpuCclRankInfo* info);
aigpuCclStatus aigpuCclGetCandidate(aigpuCclPlan plan, size_t index, aigpuCclCandidate* candidate);
aigpuCclStatus aigpuCclGetLinkStats(aigpuCclPlan plan, size_t index, aigpuCclLinkStats* stats);
aigpuCclStatus aigpuCclGetRoute(aigpuCclPlan plan, uint32_t source, uint32_t destination,
                                aigpuCclRoute* route);
aigpuCclStatus aigpuCclGetRound(aigpuCclPlan plan, size_t index, aigpuCclRound* round);
aigpuCclStatus aigpuCclGetSegment(aigpuCclPlan plan, size_t index, aigpuCclSegment* segment);
aigpuCclStatus aigpuCclGetTransfer(aigpuCclPlan plan, size_t index, aigpuCclTransfer* transfer);
aigpuCclStatus aigpuCclVerify(aigpuCclPlan plan);

typedef struct {
  const void* input;
  size_t input_bytes;
  void* output;
  size_t output_bytes;
} aigpuCclBinding;

typedef struct {
  size_t transfers;
  size_t combined_elements;
  size_t saturated_elements;
  uint64_t payload_bytes;
} aigpuCclStatistics;

// Submit the entire collective synchronously on host buffers. Provide
// exact sizes, one binding per rank. Inputs can alias any output. Outputs
// must be mutually disjoint. The optional stats record must be disjoint
// from all buffers. Failure leaves output data and statistics unmodified.
aigpuCclStatus aigpuCclExecute(aigpuCclPlan plan, const aigpuCclBinding* bindings,
                               size_t count, aigpuCclStatistics* stats);

// Encode/decode native float arrays to/from little-endian collective
// storage. Buffer lengths must exactly match the element count.
aigpuCclStatus aigpuCclEncode(aigpuCclType type, aigpuCclOverflow overflow,
                              const float* values, size_t count, void* output, size_t bytes);
aigpuCclStatus aigpuCclDecode(aigpuCclType type, const void* input, size_t bytes,
                              float* values, size_t count);

typedef struct {
  aigpuCclDirection direction;
  uint32_t peer;
  size_t event;
  size_t bytes;
} aigpuCclStep;

// For custom transports, begin one participant per rank and drive
// its prescribed event order. Only one caller should advance each
// participant. FINISH reports the output size in bytes. Send/receive
// packet lengths are exact. A participant must be released after use.
aigpuCclStatus aigpuCclBegin(aigpuCclPlan plan, uint32_t rank, const void* input, size_t bytes,
                             aigpuCclParticipant* participant);
aigpuCclStatus aigpuCclNext(aigpuCclParticipant participant, aigpuCclStep* step);
aigpuCclStatus aigpuCclSend(aigpuCclParticipant participant, size_t event,
                            void* output, size_t bytes);
aigpuCclStatus aigpuCclReceive(aigpuCclParticipant participant, size_t event,
                               const void* input, size_t bytes);
aigpuCclStatus aigpuCclFinish(aigpuCclParticipant participant, void* output, size_t bytes,
                              size_t* saturated);

#ifdef __cplusplus
}
#endif
#endif

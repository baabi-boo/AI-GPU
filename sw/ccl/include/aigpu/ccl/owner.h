// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_CCL_OWNER_H
#define AIGPU_CCL_OWNER_H

#include <aigpu/ccl.h>

#ifdef __cplusplus
extern "C" {
#endif

// Standalone owner-local retrieval. Handles belong to this library
// instance only. No CCL group, memory handle or raw device is borrowed.
#define AIGPU_CCL_OWNER_VERSION 1u
#define AIGPU_CCL_OWNER_NO_PADDING UINT32_MAX

typedef uint64_t aigpuCclOwner;
typedef uint64_t aigpuCclOwnerToken;

enum {
  AIGPU_CCL_OWNER_HOST = 1,
  AIGPU_CCL_OWNER_SIMX = 2
};

enum {
  AIGPU_CCL_OWNER_DOT = 1,
  AIGPU_CCL_OWNER_COSINE = 2
};

// Obtain initialized options with aigpuCclOwnerDefaults. For a SimX
// engine supply a trusted RV64 .vxbin path and set VORTEX_DRIVER=simx.
// The host backend requires image == NULL and block_threads == 1.
typedef struct {
  uint32_t struct_size;
  uint32_t backend;
  uint32_t block_threads;
  uint32_t reserved;
  uint64_t host_bytes;
  uint64_t device_bytes;
  uint64_t products;
  const char* image;
} aigpuCclOwnerOptions;

// Global row IDs are in [0, rows). This owner holds [first, first+owned).
// Width counts coordinates, tile is the maximum rows per push.
// k is the global requested depth and may exceed this owner's row count.
// Exclusions are sorted global IDs, possibly belonging to other owners.
typedef struct {
  uint32_t struct_size;
  uint32_t metric;
  uint32_t rows;
  uint32_t first;
  uint32_t owned;
  uint32_t width;
  uint32_t queries;
  uint32_t k;
  uint32_t padding;
  uint32_t tile;
  uint32_t exclusions;
  uint32_t reserved;
} aigpuCclOwnerShape;

// Required immutable inputs at Begin. All element counts exclude byte
// padding. Offsets start at zero and cover exclusions, with one end
// sentinel. They may be omitted only when there are no exclusions.
typedef struct {
  const float* queries;
  const uint64_t* offsets;
  const uint32_t* exclusions;
  uint64_t query_elements;
  uint64_t offset_elements;
  uint64_t excluded_elements;
} aigpuCclOwnerInput;

// Typed extension. Both matrices are C-contiguous rows of unscaled
// little-endian CCL scalars. The query matrix length is in BYTES,
// the two filter lengths in elements. Query and table types may differ.
typedef struct {
  const void* queries;
  const uint64_t* offsets;
  const uint32_t* exclusions;
  uint64_t query_bytes;
  uint64_t offset_elements;
  uint64_t excluded_elements;
} aigpuCclOwnerTypedInput;

// Exact width of one rank's reply is capacity = min(k, nonpadding
// owner rows). Empty batches and zero capacity consume no tiles.
// Maximum products count queried coordinates before filtering.
// Array budgets exclude caller storage and runtime overhead.
typedef struct {
  uint32_t capacity;
  uint32_t scan_rows;
  uint32_t maximum_tile;
  uint32_t minimum_pushes;
  uint64_t products;
  uint64_t pairs;
  uint64_t host_bytes;
  uint64_t device_bytes;
  uint64_t upload_bytes;
  uint64_t download_bytes;
} aigpuCclOwnerPlan;

typedef struct {
  int64_t row;
  double score;
} aigpuCclOwnerPair;

// Progress is meaningful only for the current token. Discard an
// aborted transaction with Cancel or close the engine.
typedef struct {
  uint32_t next;
  uint32_t remaining;
  uint32_t pushes;
  uint32_t aborted;
} aigpuCclOwnerProgress;

// Counters describe one successful operation. Products count dot
// coordinates after filtering. Norm products are additional squares.
// Device traffic covers data buffers, excluding arguments and images.
typedef struct {
  uint32_t backend;
  uint32_t pushes;
  uint32_t launches;
  uint32_t block_threads;
  uint64_t products;
  uint64_t norm_products;
  uint64_t filtered;
  uint64_t considered;
  uint64_t replacements;
  uint64_t selected;
  uint64_t sentinels;
  uint64_t upload_bytes;
  uint64_t download_bytes;
  uint64_t issued_threads;
  uint64_t execution_ns;
} aigpuCclOwnerReceipt;

uint32_t aigpuCclOwnerVersion(void);
// Bitmask of the backend constants above. Device availability is
// checked separately on Open. A failed Open never changes backend.
uint32_t aigpuCclOwnerBackends(void);
const char* aigpuCclOwnerLastError(void);

aigpuCclStatus aigpuCclOwnerDefaults(uint32_t backend, aigpuCclOwnerOptions* options);
aigpuCclStatus aigpuCclOwnerOpen(const aigpuCclOwnerOptions* options, aigpuCclOwner* engine);
aigpuCclStatus aigpuCclOwnerClose(aigpuCclOwner engine);
aigpuCclStatus aigpuCclOwnerEstimate(aigpuCclOwner engine, const aigpuCclOwnerShape* shape,
                                    aigpuCclOwnerPlan* plan);

// One active transaction per engine. The token is unique within this
// engine. Begin snapshots the query and filter arrays before returning.
aigpuCclStatus aigpuCclOwnerBegin(aigpuCclOwner engine, const aigpuCclOwnerShape* shape,
                                 const aigpuCclOwnerInput* input, aigpuCclOwnerToken* token);
aigpuCclStatus aigpuCclOwnerInspect(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                   aigpuCclOwnerProgress* progress);

// Submit consecutive nonempty dense row-major tiles in ascending
// global order. Storage may be reused as soon as this call returns.
aigpuCclStatus aigpuCclOwnerPush(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                uint32_t first, uint32_t rows, const float* values,
                                uint64_t elements);

// Successful completion consumes the token. The output buffer must
// hold exactly plan.pairs entries. Results are query-major, sorted
// by decreasing score and increasing ID with a (-1, -inf) suffix.
// Both outputs are written only on success and must not overlap.
aigpuCclStatus aigpuCclOwnerFinish(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                  aigpuCclOwnerPair* output, uint64_t pairs,
                                  aigpuCclOwnerReceipt* receipt);
aigpuCclStatus aigpuCclOwnerCancel(aigpuCclOwner engine, aigpuCclOwnerToken token);

// Optional AIGPU_CCL_OWNER_TYPED_1 symbols. The original FP32 calls
// remain available on the same engine. All types in aigpuCclType are
// supported, including signed two's-complement INT8 without zero points.
// The type of every push must agree with the table type at Begin.
// Any non-finite coordinate is rejected before starting a scan or
// advancing the cursor, including coordinates in filtered rows.
aigpuCclStatus aigpuCclOwnerEstimateTyped(aigpuCclOwner engine, const aigpuCclOwnerShape* shape,
                                         aigpuCclType query_type, aigpuCclType table_type,
                                         aigpuCclOwnerPlan* plan);
aigpuCclStatus aigpuCclOwnerBeginTyped(aigpuCclOwner engine, const aigpuCclOwnerShape* shape,
                                      aigpuCclType query_type, aigpuCclType table_type,
                                      const aigpuCclOwnerTypedInput* input,
                                      aigpuCclOwnerToken* token);
aigpuCclStatus aigpuCclOwnerPushTyped(aigpuCclOwner engine, aigpuCclOwnerToken token,
                                     uint32_t first, uint32_t rows, aigpuCclType table_type,
                                     const void* values, uint64_t bytes);

#ifdef __cplusplus
}
#endif

#endif

// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_DECODE_H
#define AIGPU_DNN_DECODE_H

#include "../ctc/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_DECODE_API __attribute__((visibility("default")))
#else
#define AIGPU_DECODE_API
#endif

enum {
  AIGPU_DECODE_GREEDY,
  AIGPU_DECODE_PREFIX,
  AIGPU_DECODE_FORCED
};

enum {
  AIGPU_DECODE_BIAS = 1,
  AIGPU_DECODE_TRANSITION = 2,
  AIGPU_DECODE_WINDOWS = 4,
  AIGPU_DECODE_TIMESTAMPS = 8,
  AIGPU_DECODE_ALLOW_MISSING = 16
};

/* CTC inference. B batches, T frames, C classes, N requested paths.
 * kind accepts AIGPU_CTC_LOGITS and AIGPU_CTC_LOG_PROBS with CTC
 * score, blank, length, scale, bias and cap conventions.
 *
 * PREFIX uses a beam width from 1 to 65535. N lies in [1,beam].
 * top=0 admits all label extensions. Positive top <= C-1 keeps
 * that many highest scoring nonblank classes per frame for new
 * extensions. Blank and repeat continuations remain available.
 * Positive threshold prunes prefixes further than this log score
 * below the best at each step. Zero disables this pruning. bonus
 * adds to each newly appended label, as does the optional bigram
 * transition from the previous label or blank for the first one.
 * Other methods require N=1, beam=top=threshold=bonus=0.
 *
 * FORCED takes a padded reference transcript with S target slots.
 * Only this method admits target windows and ALLOW_MISSING. It
 * requires TIMESTAMPS. For all other methods set S=0.
 * TIMESTAMPS requires a traceback stride from 1 to T. Otherwise
 * set stride to zero. */
typedef struct aigpu_decode_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t classes;
  uint32_t targets;
  uint32_t blank;
  uint32_t kind;
  uint32_t method;
  uint32_t flags;
  uint32_t beam;
  uint32_t paths;
  uint32_t top;
  uint32_t stride;
  float scale;
  float cap;
  float bonus;
  float threshold;
} aigpu_decode_shape;

typedef struct aigpu_decode_sizes {
  uint64_t score_elements;
  uint64_t target_elements;
  uint64_t row_elements;
  uint64_t path_elements;
  uint64_t trie_nodes;
  uint64_t states;
  uint64_t checkpoint_rows;
  uint64_t search_bytes;
  uint64_t candidate_bytes;
  uint64_t traceback_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_decode_sizes;

/* Contiguous finite FP32 and uint32_t arrays. Provide NULL for
 * omitted or zero-sized arrays. Output arrays must be disjoint
 * from inputs and from each other. Outputs publish only after the
 * full call succeeds. Counts can be smaller than N. A missing
 * forced path fails the request unless ALLOW_MISSING permits zero
 * count. Unused labels and alignment slots hold blank. All other
 * unused result slots hold zero.
 *
 * Rank scores are the greedy frame sum, retained prefix log mass
 * including extension scores, or forced Viterbi log mass. The six
 * optional TIMESTAMPS arrays describe the exact acoustic alignment
 * of each returned transcript, ignoring prefix pruning and bonuses.
 * Tied optimal alignments need not reproduce greedy tie choices.
 * The start/stop arrays describe nonblank runs in transcript order.
 * All time indices use zero-based half-open intervals. */
typedef struct aigpu_decode_arrays {
  const float* scores;             /* [B,T,C] */
  const uint32_t* input_lengths;   /* [B] */
  const float* bias;               /* [C] */
  const float* transition;         /* [C,C] */
  const uint32_t* targets;         /* [B,S] */
  const uint32_t* target_lengths;  /* [B], FORCED only */
  const uint32_t* first;           /* [B,S], earliest allowed frame */
  const uint32_t* stop;            /* [B,S], exclusive bound */
  uint32_t* counts;                /* [B] */
  uint32_t* lengths;               /* [B,N] */
  uint32_t* labels;                /* [B,N,T] */
  float* rank_scores;              /* [B,N] */
  uint32_t* alignment;             /* [B,N,T], frame classes */
  float* frame_scores;             /* [B,N,T], frame log probabilities */
  uint32_t* starts;                /* [B,N,T], run starts */
  uint32_t* stops;                 /* [B,N,T], run ends */
  float* viterbi;                  /* [B,N] */
  float* likelihood;               /* [B,N], log mass of all matching paths */
} aigpu_decode_arrays;

AIGPU_DECODE_API int32_t aigpu_decode_requirements(const aigpu_decode_shape* shape,
                                                  aigpu_decode_sizes* sizes);

AIGPU_DECODE_API int32_t aigpu_decode_host(const aigpu_decode_shape* shape,
                                          const aigpu_decode_arrays* arrays, uint32_t workers);

AIGPU_DECODE_API int32_t aigpu_decode_run(void* handle, const aigpu_decode_shape* shape,
                                         const aigpu_decode_arrays* arrays);

#undef AIGPU_DECODE_API
#ifdef __cplusplus
}
#endif
#endif

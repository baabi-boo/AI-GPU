// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_RNNT_H
#define AIGPU_DNN_RNNT_H

#include "../ctc/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_RNNT_API __attribute__((visibility("default")))
#else
#define AIGPU_RNNT_API
#endif

enum {
  AIGPU_RNNT_LOGITS = AIGPU_CTC_LOGITS,
  AIGPU_RNNT_LOG_PROBS = AIGPU_CTC_LOG_PROBS,
  AIGPU_RNNT_PROJECTED = AIGPU_CTC_PROJECTED,
  AIGPU_RNNT_JOINT
};

enum {
  AIGPU_RNNT_LINEAR,
  AIGPU_RNNT_TANH,
  AIGPU_RNNT_RELU,
  AIGPU_RNNT_SILU
};

enum {
  AIGPU_RNNT_WEIGHTS = 1,
  AIGPU_RNNT_BIAS = 2,
  AIGPU_RNNT_JOINT_BIAS = 4,
  AIGPU_RNNT_WINDOWS = 8,
  AIGPU_RNNT_ZERO_INFINITY = 16,
  AIGPU_RNNT_POSTERIOR = 32
};

enum {
  AIGPU_RNNT_D_SCORES = 1,
  AIGPU_RNNT_D_ENCODER = 2,
  AIGPU_RNNT_D_PREDICTOR = 4,
  AIGPU_RNNT_D_PROJECTION = 8,
  AIGPU_RNNT_D_JOINT_BIAS = 16,
  AIGPU_RNNT_D_BIAS = 32,
  AIGPU_RNNT_D_WEIGHTS = 64
};

/* RNN transducer loss. B batches, T maximum time steps, C classes,
 * S maximum target length. Put U=S+1 for the prediction axis.
 * A blank advances time. A label appends exactly the next target,
 * without advancing time. A path must emit all targets before its
 * final blank. Distinct labels, including repeats, may share a frame.
 *
 * Direct kinds take scores and follow CTC score and gradient rules.
 * They require hidden=0, activation=LINEAR. JOINT uses H=hidden>0
 * and computes z = activation(encoder[t] + predictor[u] + joint_bias)
 * followed by projection @ z. As in LOGITS, scale is applied before
 * optional class bias, tanh cap and log softmax.
 *
 * Use the AIGPU_CTC reduction values. Windows constrain each target
 * emission to first <= time < stop, with stop <= input_length.
 * Nonnegative delay subtracts delay*time/max(1,input_length-1) from
 * each emitted label's log probability after score normalization.
 * Set stride in [1,T] for a posterior or any derivative except a
 * weight-only request. Otherwise set stride=0. Always set reserved=0.
 * Impossible items fail unless ZERO_INFINITY maps all their outputs
 * to zero while leaving the batch reduction denominator unchanged. */
typedef struct aigpu_rnnt_shape {
  uint32_t batches;
  uint32_t tokens;
  uint32_t classes;
  uint32_t targets;
  uint32_t hidden;
  uint32_t blank;
  uint32_t kind;
  uint32_t activation;
  uint32_t reduction;
  uint32_t flags;
  uint32_t gradients;
  uint32_t stride;
  float scale;
  float cap;
  float delay;
  uint32_t reserved;
} aigpu_rnnt_shape;

typedef struct aigpu_rnnt_sizes {
  uint64_t cells;
  uint64_t score_elements;
  uint64_t encoder_elements;
  uint64_t predictor_elements;
  uint64_t projection_elements;
  uint64_t target_elements;
  uint64_t loss_elements;
  uint64_t upstream_elements;
  uint64_t checkpoint_rows;
  uint64_t lattice_bytes;
  uint64_t joint_bytes;
  uint64_t adjoint_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_rnnt_sizes;

/* Finite contiguous FP32 tensors and unsigned 32-bit controls.
 * Supply NULL for unused or zero-sized pointers. Active targets must
 * be in range and nonblank. Posterior planes store the probability
 * of taking each edge given the complete transcript.
 * Unvisited and padded cells have zero posterior and score gradient.
 * An upstream matching loss is required exactly for derivative calls.
 * All output ranges are disjoint from each other and from every input.
 * Results publish only after the complete request succeeds. */
typedef struct aigpu_rnnt_arrays {
  const float* scores;            /* [B,T,U,C], direct only */
  const float* encoder;           /* [B,T,H], JOINT only */
  const float* predictor;         /* [B,U,H], JOINT only */
  const float* projection;        /* [C,H], JOINT only */
  const float* joint_bias;        /* [H], JOINT only */
  const float* bias;              /* [C] */
  const float* weights;           /* [B], nonnegative */
  const float* upstream;
  const uint32_t* targets;        /* [B,S] */
  const uint32_t* input_lengths;  /* [B] */
  const uint32_t* target_lengths; /* [B] */
  const uint32_t* first;          /* [B,S] */
  const uint32_t* stop;           /* [B,S] */
  float* loss;
  float* blank_posterior;         /* [B,T,U] */
  float* label_posterior;         /* [B,T,U] */
  float* d_scores;
  float* d_encoder;
  float* d_predictor;
  float* d_projection;
  float* d_joint_bias;
  float* d_bias;
  float* d_weights;
} aigpu_rnnt_arrays;

AIGPU_RNNT_API int32_t aigpu_rnnt_requirements(const aigpu_rnnt_shape* shape,
                                              aigpu_rnnt_sizes* sizes);

AIGPU_RNNT_API int32_t aigpu_rnnt_host(const aigpu_rnnt_shape* shape,
                                      const aigpu_rnnt_arrays* arrays, uint32_t workers);

AIGPU_RNNT_API int32_t aigpu_rnnt_run(void* handle, const aigpu_rnnt_shape* shape,
                                     const aigpu_rnnt_arrays* arrays);

#undef AIGPU_RNNT_API
#ifdef __cplusplus
}
#endif
#endif

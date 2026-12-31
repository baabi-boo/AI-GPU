// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_CHANNEL_NORM_H
#define AIGPU_DNN_CHANNEL_NORM_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_CHANNEL_API __attribute__((visibility("default")))
#else
#define AIGPU_CHANNEL_API
#endif

enum {
  AIGPU_CHANNEL_X,
  AIGPU_CHANNEL_GAIN,
  AIGPU_CHANNEL_BIAS,
  AIGPU_CHANNEL_RESIDUAL,
  AIGPU_CHANNEL_MEAN,
  AIGPU_CHANNEL_VARIANCE,
  AIGPU_CHANNEL_COUNT
};

enum {
  AIGPU_CHANNEL_BATCH,
  AIGPU_CHANNEL_INSTANCE,
  AIGPU_CHANNEL_GROUP,
  AIGPU_CHANNEL_FROZEN
};

enum {
  AIGPU_CHANNEL_IDENTITY,
  AIGPU_CHANNEL_RELU,
  AIGPU_CHANNEL_SILU,
  AIGPU_CHANNEL_GELU,
  AIGPU_CHANNEL_GELU_TANH
};

enum {
  AIGPU_CHANNEL_LAST = 1,
  AIGPU_CHANNEL_ENABLED = 2,
  AIGPU_CHANNEL_SAVE = 4,
  AIGPU_CHANNEL_RMS = 8
};

/* X, RESIDUAL and result are [B,C,*input] or [B,*input,C] with LAST.
 * Other operands are [C]. Set unused dimensions to zero. Rank may be
 * zero for a single spatial site. Use 1u << operand for optional inputs
 * and gradients. X is required. A binary ENABLED mask [B,*input] removes
 * sites from both statistics and outputs. Normalization precedes the
 * gain and bias, additive residual and pointwise activation in that order.
 *
 * BATCH reduces over all active sites per channel. INSTANCE reduces
 * over active sites separately in each image and channel. GROUP uses
 * equal contiguous groups per image and optionally RMS normalization.
 * Set groups to zero outside GROUP. FROZEN applies the supplied MEAN
 * and VARIANCE instead of the sample statistics.
 *
 * MEAN and VARIANCE must be supplied together. Required for FROZEN,
 * unavailable in GROUP. In BATCH and INSTANCE they request running
 * updates using (1-momentum)*old + momentum*observed, with an unbiased
 * observed variance. Set momentum to zero when updates are absent.
 * Derivatives for MEAN and VARIANCE are available only in FROZEN.
 * Use positive epsilon and a partition count in [1,256] no larger
 * than the reduction extent. Use zero partitions in FROZEN. */
typedef struct aigpu_channel_shape {
  uint32_t rank;
  uint32_t input[3];
  uint32_t batches;
  uint32_t channels;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t mode;
  uint32_t groups;
  uint32_t activation;
  uint32_t partitions;
  float epsilon;
  float momentum;
} aigpu_channel_shape;

typedef struct aigpu_channel_sizes {
  uint64_t elements[AIGPU_CHANNEL_COUNT];
  uint64_t result_elements;
  uint64_t records;            /* C, B*C or B*groups */
  uint64_t reduction_elements; /* maximum observations per record */
  uint64_t saved_elements;     /* length of each optional saved array */
  uint64_t updated_elements;   /* length of each optional updated array */
  uint64_t partial_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_channel_sizes;

/* Finite contiguous FP32 arrays. Provide upstream exactly for selected
 * derivatives. SAVE emits per-record mean and inverse standard deviation
 * used by normalization. Empty records return zero for both. Running
 * updates are separate [C] results and are never differentiated. Keep
 * destinations disjoint from all other arrays. Absent pointers are NULL. */
typedef struct aigpu_channel_arrays {
  const float* inputs[AIGPU_CHANNEL_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* saved_mean;
  float* saved_inverse;
  float* updated_mean;
  float* updated_variance;
  float* derivatives[AIGPU_CHANNEL_COUNT];
} aigpu_channel_arrays;

AIGPU_CHANNEL_API int32_t aigpu_channel_requirements(const aigpu_channel_shape* shape,
                                                   aigpu_channel_sizes* sizes);

AIGPU_CHANNEL_API int32_t aigpu_channel_host(const aigpu_channel_shape* shape,
                                           const aigpu_channel_arrays* arrays, uint32_t workers);

AIGPU_CHANNEL_API int32_t aigpu_channel_run(void* handle, const aigpu_channel_shape* shape,
                                          const aigpu_channel_arrays* arrays);

#undef AIGPU_CHANNEL_API

#ifdef __cplusplus
}
#endif
#endif

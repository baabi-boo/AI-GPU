// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_RESAMPLE_H
#define AIGPU_DNN_RESAMPLE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_RESAMPLE_API __attribute__((visibility("default")))
#else
#define AIGPU_RESAMPLE_API
#endif

enum {
  AIGPU_RESAMPLE_HANN,
  AIGPU_RESAMPLE_KAISER,
  AIGPU_RESAMPLE_BLACKMAN
};

enum {
  AIGPU_RESAMPLE_ZERO,
  AIGPU_RESAMPLE_REFLECT,
  AIGPU_RESAMPLE_BORDER,
  AIGPU_RESAMPLE_CIRCULAR
};

enum {
  AIGPU_RESAMPLE_RAW,
  AIGPU_RESAMPLE_NORMALIZE,
  AIGPU_RESAMPLE_VALID
};

enum {
  AIGPU_RESAMPLE_LENGTHS = 1,
  AIGPU_RESAMPLE_DELAYS = 2,
  AIGPU_RESAMPLE_TABLE = 4,
  AIGPU_RESAMPLE_D_INPUT = 8,
  AIGPU_RESAMPLE_D_DELAYS = 16,
  AIGPU_RESAMPLE_D_ROLLOFF = 32,
  AIGPU_RESAMPLE_D_BETA = 64
};

/* Rational band-limited resampling, [batch,channel,time] layout.
 * For S input samples produce ceil(S*target_rate/source_rate) outputs.
 * With count>0 select that many global output indices starting at first.
 * With count=0 require first=0 and compute all outputs. Optional delays
 * in [-.5,.5] shift sampling centers in input sample units, independently
 * for each record. A positive delay samples later in the source.
 *
 * Bandwidth a=rolloff*min(1,target_rate/source_rate), 0<rolloff<=1.
 * The interpolation at center t uses taps a*sinc(x)*window(x/lobes)
 * where x=a*(source_index-t), sinc(x)=sin(pi*x)/(pi*x) and |x|<lobes.
 * Tap and derivatives are zero outside and at the support boundary.
 * Require lobes>=1 and ceil(lobes/a)<=2^20. For KAISER use beta in
 * [0,64], otherwise beta=0. TABLE retains a reusable polyphase bank.
 * NORMALIZE divides by the sum of all taps. VALID divides by the sum
 * of in-range taps only and requires ZERO padding. RAW skips division.
 * Set reserved=0. */
typedef struct aigpu_resample_shape {
  uint32_t batches;
  uint32_t channels;
  uint32_t samples;
  uint32_t source_rate;
  uint32_t target_rate;
  uint32_t lobes;
  uint32_t window;
  uint32_t padding;
  uint32_t normalization;
  uint32_t flags;
  float rolloff;
  float beta;
  uint64_t first;
  uint64_t count;
  uint32_t reserved[2];
} aigpu_resample_shape;

typedef struct aigpu_resample_sizes {
  uint64_t up;
  uint64_t down;
  uint64_t radius;
  uint64_t taps;
  uint64_t phases;
  uint64_t total_samples;
  uint64_t selected_samples;
  uint64_t input_elements;
  uint64_t result_elements;
  uint64_t upstream_elements;
  uint64_t coefficient_bytes;
  uint64_t transpose_bytes;
  uint64_t partial_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_resample_sizes;

/* All FP32 arrays are contiguous and finite, including unused padding.
 * Optional lengths bound the active source prefix in each record and
 * thus its active output prefix. Extra result samples and gradients
 * are zero. D_DELAYS requires DELAYS and D_BETA requires KAISER.
 * Supply upstream in result layout exactly for derivative calls.
 * Unused pointers must be null. Results must be disjoint from the
 * inputs and each other. All results publish together on success. */
typedef struct aigpu_resample_arrays {
  const float* input;
  const float* delays;       /* [batches] */
  const float* upstream;
  const uint32_t* lengths;   /* [batches], each <= samples */
  float* result;
  float* d_input;
  float* d_delays;           /* [batches] */
  float* d_rolloff;          /* scalar */
  float* d_beta;             /* scalar */
} aigpu_resample_arrays;

AIGPU_RESAMPLE_API int32_t aigpu_resample_requirements(const aigpu_resample_shape* shape,
                                                      aigpu_resample_sizes* sizes);

AIGPU_RESAMPLE_API int32_t aigpu_resample_host(const aigpu_resample_shape* shape,
                                              const aigpu_resample_arrays* arrays,
                                              uint32_t workers);

AIGPU_RESAMPLE_API int32_t aigpu_resample_run(void* handle, const aigpu_resample_shape* shape,
                                             const aigpu_resample_arrays* arrays);

#undef AIGPU_RESAMPLE_API
#ifdef __cplusplus
}
#endif
#endif

// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_MEL_H
#define AIGPU_DNN_MEL_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_MEL_API __attribute__((visibility("default")))
#else
#define AIGPU_MEL_API
#endif

enum {
  AIGPU_MEL_HTK,
  AIGPU_MEL_SLANEY,
  AIGPU_MEL_LINEAR_HZ,
  AIGPU_MEL_CUSTOM
};

enum {
  AIGPU_MEL_IDENTITY,
  AIGPU_MEL_LOG,
  AIGPU_MEL_LOG10,
  AIGPU_MEL_DECIBEL,
  AIGPU_MEL_LOG1P
};

enum {
  AIGPU_MEL_COMPLEX = 1,
  AIGPU_MEL_AREA = 2,
  AIGPU_MEL_LENGTHS = 4,
  AIGPU_MEL_ORTHO = 8,
  AIGPU_MEL_REQUIRE_NONEMPTY = 16,
  AIGPU_MEL_RETURN_BANK = 32,
  AIGPU_MEL_D_INPUT = 64,
  AIGPU_MEL_D_FILTER = 128
};

/* Mel features, optional cepstra and time derivatives.
 * B batches, T frames, K=floor(fft/2)+1 nonnegative frequencies,
 * M bands and C=cepstra when nonzero, otherwise C=M.
 *
 * Input consists of complex STFT pairs or nonnegative magnitudes.
 * Each bin contributes magnitude^power with power in [1,4]. A real
 * power spectrum can be passed directly with power=1. The derivative
 * at complex zero is zero. For real zero the power=1 derivative is one.
 *
 * Generated triangular filters have M+2 equally spaced vertices in
 * the chosen frequency scale over [low,high] Hz. Require
 * 0 <= low < high <= sample_rate/2. AREA multiplies by 2/base_width.
 * CUSTOM uses nonnegative filter weights and requires sample_rate,
 * low, high and AREA all zero. REQUIRE_NONEMPTY rejects empty bands.
 *
 * Compression takes band energy e. IDENTITY returns e, LOG1P returns
 * ln(1+e) and both require minimum=0. Other modes use max(e, minimum)
 * for a strictly positive minimum; at equality use the zero derivative.
 * DECIBEL is log10 times 20/power. For top>0 raise every compressed
 * value below its active sequence maximum minus top to that limit.
 * This requires logarithmic compression. Apply gain and bias after
 * clipping. The clipping pullback splits ties for the maximum evenly.
 *
 * For cepstra in [1,M], apply a DCT-II with leading factor 2 or
 * orthonormal scaling under ORTHO. A positive lifter multiplies
 * coefficient c by 1+lifter/2*sin(pi*(c+1)/lifter). With cepstra=0,
 * require lifter=0 and ORTHO off. Order 1 or 2 appends regression
 * deltas with repeated endpoints and radius in [1,64]. Order 0
 * requires radius=0. Set reserved=0. */
typedef struct aigpu_mel_shape {
  uint32_t batches;
  uint32_t frames;
  uint32_t fft;
  uint32_t bands;
  uint32_t cepstra;
  uint32_t order;
  uint32_t radius;
  uint32_t mode;
  uint32_t compression;
  uint32_t flags;
  float sample_rate;
  float low;
  float high;
  float power;
  float minimum;
  float top;
  float gain;
  float bias;
  float lifter;
  uint32_t reserved;
} aigpu_mel_shape;

typedef struct aigpu_mel_sizes {
  uint64_t bins;
  uint64_t channels;
  uint64_t input_elements;
  uint64_t filter_elements;
  uint64_t result_elements;
  uint64_t upstream_elements;
  uint64_t bank_elements;
  uint64_t table_bytes;
  uint64_t energy_bytes;
  uint64_t feature_bytes;
  uint64_t adjoint_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_mel_sizes;

/* Contiguous finite FP32 data. Optional lengths in [0,T] select
 * valid frame prefixes. Extra inputs are ignored and extra outputs
 * are zero. Supply upstream in result layout exactly for derivative
 * calls. D_FILTER requires CUSTOM. RETURN_BANK reports the filter
 * matrix for inspection without an upstream. Unused pointers must
 * be null. Results must be disjoint from inputs and each other.
 * Successful calls publish all results together. */
typedef struct aigpu_mel_arrays {
  const float* input;    /* [B,T,K] or [B,T,K,2] real then imaginary */
  const float* filter;   /* [M,K] */
  const float* upstream;
  const uint32_t* lengths;
  float* result;         /* [B,T,order+1,C] */
  float* d_input;
  float* d_filter;
  float* bank;           /* [M,K] */
} aigpu_mel_arrays;

AIGPU_MEL_API int32_t aigpu_mel_requirements(const aigpu_mel_shape* shape,
                                            aigpu_mel_sizes* sizes);

AIGPU_MEL_API int32_t aigpu_mel_host(const aigpu_mel_shape* shape,
                                    const aigpu_mel_arrays* arrays, uint32_t workers);

AIGPU_MEL_API int32_t aigpu_mel_run(void* handle, const aigpu_mel_shape* shape,
                                   const aigpu_mel_arrays* arrays);

#undef AIGPU_MEL_API
#ifdef __cplusplus
}
#endif
#endif

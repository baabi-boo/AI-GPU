// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_STFT_H
#define AIGPU_DNN_STFT_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_STFT_API __attribute__((visibility("default")))
#else
#define AIGPU_STFT_API
#endif

enum {
  AIGPU_STFT_RECTANGULAR,
  AIGPU_STFT_HANN,
  AIGPU_STFT_HAMMING,
  AIGPU_STFT_BLACKMAN,
  AIGPU_STFT_BLACKMAN_HARRIS,
  AIGPU_STFT_BARTLETT,
  AIGPU_STFT_CUSTOM
};

enum {
  AIGPU_STFT_ZERO,
  AIGPU_STFT_REFLECT,
  AIGPU_STFT_BORDER,
  AIGPU_STFT_CIRCULAR
};

enum {
  AIGPU_STFT_CENTER = 1,
  AIGPU_STFT_PAD_END = 2,
  AIGPU_STFT_ONE_SIDED = 4,
  AIGPU_STFT_UNITARY = 8,
  AIGPU_STFT_SYMMETRIC = 16,
  AIGPU_STFT_INVERSE = 32,
  AIGPU_STFT_LENGTHS = 64,
  AIGPU_STFT_ALLOW_GAPS = 128,
  AIGPU_STFT_D_INPUT = 256,
  AIGPU_STFT_D_WINDOW = 512,
  AIGPU_STFT_ENVELOPE = 1024
};

/* Real short-time Fourier transform, overlap-add synthesis and pullbacks.
 * B batches, S samples, N=fft in [1,2^20], hop>0 and W=window in [1,N].
 * Window starts at floor((N-W)/2) inside each N-point frame. Generated
 * windows are periodic unless SYMMETRIC. Supply coefficients for CUSTOM.
 * CENTER adds floor(N/2) conceptual samples to each end. PAD_END rounds
 * the last hop up, retaining at least one frame for a nonempty signal.
 * Analysis extends preemphasized samples according to padding.
 * Synthesis crops to the signal and requires padding=ZERO.
 *
 * ONE_SIDED keeps floor(N/2)+1 bins. Synthesis reflects interior bins
 * by conjugation and ignores imaginary DC and even-N Nyquist. Full
 * synthesis returns the real part, with no Hermitian input requirement.
 * UNITARY scales both transforms by 1/sqrt(N). The default is unscaled
 * analysis and 1/N synthesis. Preemphasis a in [-1,1] applies
 * p[i]=x[i]-a*x[i-1] before analysis or its inverse after synthesis.
 * Synthesis divides by sum(window^2) at each real sample. Require
 * denominator > minimum (finite, >=0); ALLOW_GAPS zeroes uncovered
 * output samples and resets the inverse filter there. Use minimum=0
 * for analysis. ENVELOPE optionally reports the synthesis denominator
 * for either direction, without gradients through this extra output.
 * Set reserved=0. */
typedef struct aigpu_stft_shape {
  uint32_t batches;
  uint32_t samples;
  uint32_t fft;
  uint32_t hop;
  uint32_t window;
  uint32_t mode;
  uint32_t padding;
  uint32_t flags;
  float preemphasis;
  float minimum;
  uint32_t reserved[2];
} aigpu_stft_shape;

typedef struct aigpu_stft_sizes {
  uint64_t frames;
  uint64_t bins;
  uint64_t transform_size;
  uint64_t signal_elements;
  uint64_t spectrum_elements;
  uint64_t input_elements;
  uint64_t output_elements;
  uint64_t upstream_elements;
  uint64_t table_bytes;
  uint64_t transform_bytes;
  uint64_t overlap_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_stft_sizes;

/* Signal [B,S]. Spectrum [B,frames,bins,2] with real then imaginary.
 * Analysis maps signal to spectrum; synthesis interchanges them.
 * Optional lengths restrict the signal to [0,length) in each batch
 * and select the corresponding number of frames under the same rules.
 * Extra rows and samples are ignored on input and zeroed on output.
 * All FP32 inputs including padding are finite. Supply upstream in
 * output layout exactly when requesting any derivative. D_WINDOW is
 * available for CUSTOM only. Unused pointers must be null. Results are
 * disjoint from each other and inputs, and publish together on success. */
typedef struct aigpu_stft_arrays {
  const float* input;
  const float* coefficients; /* [W] */
  const float* upstream;
  const uint32_t* lengths;   /* [B], each <= S */
  float* output;
  float* d_input;
  float* d_window;
  float* envelope;           /* [B,S] */
} aigpu_stft_arrays;

AIGPU_STFT_API int32_t aigpu_stft_requirements(const aigpu_stft_shape* shape,
                                              aigpu_stft_sizes* sizes);

AIGPU_STFT_API int32_t aigpu_stft_host(const aigpu_stft_shape* shape,
                                      const aigpu_stft_arrays* arrays, uint32_t workers);

AIGPU_STFT_API int32_t aigpu_stft_run(void* handle, const aigpu_stft_shape* shape,
                                     const aigpu_stft_arrays* arrays);

#undef AIGPU_STFT_API
#ifdef __cplusplus
}
#endif
#endif

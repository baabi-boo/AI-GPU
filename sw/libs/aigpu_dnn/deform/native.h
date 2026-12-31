// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_DEFORM_H
#define AIGPU_DNN_DEFORM_H

#include "../../aigpu_flash/native.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_DEFORM_API __attribute__((visibility("default")))
#else
#define AIGPU_DEFORM_API
#endif

/* X, FILTER and OFFSET are required. Use 1u << index for optional
 * operands and selected derivatives. Let D be the spatial rank, K
 * the flattened kernel size, R the output axes, H the number of
 * offset groups and G the number of convolution groups. F is the
 * batch count unless SHARED is set, in which case F is one. */
enum {
  AIGPU_DEFORM_X,           /* [B,I,*input] or [B,*input,I] */
  AIGPU_DEFORM_FILTER,      /* [O,I/G,K] */
  AIGPU_DEFORM_OFFSET,      /* [F,H,K,D,*R] */
  AIGPU_DEFORM_MODULATION,  /* [F,H,K,*R] */
  AIGPU_DEFORM_BIAS,        /* [O] */
  AIGPU_DEFORM_COUNT
};

enum {
  AIGPU_DEFORM_RAW,
  AIGPU_DEFORM_SIGMOID,
  AIGPU_DEFORM_SOFTMAX
};

enum {
  AIGPU_DEFORM_CHANNEL_LAST = 1,
  AIGPU_DEFORM_ENABLED = 2,
  AIGPU_DEFORM_SHARED = 4,
  AIGPU_DEFORM_INDEX = 8,
  AIGPU_DEFORM_LOWER = 16
};

/* Multilinear cross-correlation with independently grouped offsets.
 * I must divide into both G and H equal contiguous groups, O into G.
 * OFFSET displacement vectors run in spatial extent order (y,x in
 * 2D). They are multiplied by positive offset_scale and added to
 * r*stride + k*dilation - before. Kernel coordinates are flattened
 * outermost axis first. The interpolation slope at a knot uses the
 * interval to its right in the extended image.
 *
 * RAW multiplies each interpolated sample by its modulation or one.
 * SIGMOID and SOFTMAX require a modulation array of logits. SOFTMAX
 * normalizes across the K taps at each offset group and site.
 * INDEX caches interpolation stencils. LOWER stores sampled columns
 * and reuses that workspace for their adjoint. */
typedef struct aigpu_deform_shape {
  aigpu_spatial_window window;
  uint32_t batches;
  uint32_t input;
  uint32_t output;
  uint32_t groups;
  uint32_t offset_groups;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t modulation;
  float offset_scale;
} aigpu_deform_shape;

typedef struct aigpu_deform_sizes {
  uint32_t output[3];
  uint32_t rank;
  uint64_t elements[AIGPU_DEFORM_COUNT];
  uint64_t result_elements;
  uint64_t stencil_bytes;
  uint64_t lowered_bytes;
  uint64_t scatter_bytes;
  uint64_t modulation_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_deform_sizes;

/* Contiguous finite FP32 arrays with disjoint output ranges. An
 * optional [B,*R] byte mask suppresses disabled sites (zero) and
 * permits enabled sites (one). CHANNEL_LAST applies only to X and
 * the result [B,O,*R] or [B,*R,O], including their adjoints.
 * Supply one upstream exactly with selected derivatives. Set every
 * absent pointer to NULL. */
typedef struct aigpu_deform_arrays {
  const float* inputs[AIGPU_DEFORM_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_DEFORM_COUNT];
} aigpu_deform_arrays;

AIGPU_DEFORM_API int32_t aigpu_deform_requirements(const aigpu_deform_shape* shape,
                                                  aigpu_deform_sizes* sizes);

AIGPU_DEFORM_API int32_t aigpu_deform_host(const aigpu_deform_shape* shape,
                                          const aigpu_deform_arrays* arrays, uint32_t workers);

AIGPU_DEFORM_API int32_t aigpu_deform_run(void* handle, const aigpu_deform_shape* shape,
                                         const aigpu_deform_arrays* arrays);

#undef AIGPU_DEFORM_API

#ifdef __cplusplus
}
#endif
#endif

// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_RESIZE_H
#define AIGPU_DNN_RESIZE_H

#include "../../aigpu_flash/native.h"
#include "../spatial/sampling.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_RESIZE_API __attribute__((visibility("default")))
#else
#define AIGPU_RESIZE_API
#endif

enum {
  AIGPU_RESIZE_X,
  AIGPU_RESIZE_GAIN,
  AIGPU_RESIZE_BIAS,
  AIGPU_RESIZE_COUNT
};

enum {
  AIGPU_RESIZE_NEAREST,
  AIGPU_RESIZE_NEAREST_EXACT,
  AIGPU_RESIZE_LINEAR,
  AIGPU_RESIZE_CUBIC,
  AIGPU_RESIZE_LANCZOS3
};

enum {
  AIGPU_RESIZE_CHANNEL_LAST = 1,
  AIGPU_RESIZE_ENABLED = 2,
  AIGPU_RESIZE_ALIGN_CORNERS = 4,
  AIGPU_RESIZE_ANTIALIAS = 8
};

/* Separable interpolation from shape.input to shape.output. NEAREST
 * uses the floor of the scaled output index. NEAREST_EXACT uses the
 * floor of the scaled pixel center. Other modes sample half-pixel
 * positions with replicated edges by default. ALIGN_CORNERS aligns
 * the two end sites. ANTIALIAS widens filters for downsampling, clips
 * to the input and normalizes each row. The two controls are mutually
 * exclusive and unavailable with the nearest modes.
 *
 * An optional learned GAIN and BIAS apply channel-wise after sampling.
 * Use 1u << index for optional and gradient fields. Absent gain and
 * bias default to one and zero respectively. */
typedef struct aigpu_resize_shape {
  aigpu_spatial_pair shape;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t mode;
} aigpu_resize_shape;

typedef struct aigpu_resize_sizes {
  uint32_t order[3]; /* selected axis order, unused entries UINT32_MAX */
  uint32_t reserved;
  uint64_t elements[AIGPU_RESIZE_COUNT];
  uint64_t result_elements;
  uint64_t filter_bytes;
  uint64_t inverse_bytes;
  uint64_t intermediate_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_resize_sizes;

/* Finite contiguous FP32 arrays. Images use [B,C,*S] or [B,*S,C]
 * with CHANNEL_LAST. ENABLED masks [B,*output] sites with binary
 * bytes. Provide output-shaped upstream exactly with derivatives.
 * All destinations are disjoint. Set absent pointers to NULL. */
typedef struct aigpu_resize_arrays {
  const float* inputs[AIGPU_RESIZE_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_RESIZE_COUNT];
} aigpu_resize_arrays;

AIGPU_RESIZE_API int32_t aigpu_resize_requirements(const aigpu_resize_shape* shape,
                                                 aigpu_resize_sizes* sizes);

AIGPU_RESIZE_API int32_t aigpu_resize_host(const aigpu_resize_shape* shape,
                                         const aigpu_resize_arrays* arrays, uint32_t workers);

AIGPU_RESIZE_API int32_t aigpu_resize_run(void* handle, const aigpu_resize_shape* shape,
                                        const aigpu_resize_arrays* arrays);

#undef AIGPU_RESIZE_API

#ifdef __cplusplus
}
#endif
#endif

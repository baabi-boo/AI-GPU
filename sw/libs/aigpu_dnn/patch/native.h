// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_PATCH_H
#define AIGPU_DNN_PATCH_H

#include "../../aigpu_flash/native.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_PATCH_API __attribute__((visibility("default")))
#else
#define AIGPU_PATCH_API
#endif

/* Select optional operands and derivatives with 1u << index. */
enum {
  AIGPU_PATCH_X,       /* image for extraction, patches for synthesis */
  AIGPU_PATCH_WEIGHT,  /* [K] or [C,K] with PER_CHANNEL */
  AIGPU_PATCH_COUNT
};

enum {
  AIGPU_PATCH_FOLD = 1,
  AIGPU_PATCH_CHANNEL_LAST = 2,
  AIGPU_PATCH_TAP_LAST = 4,
  AIGPU_PATCH_ENABLED = 8,
  AIGPU_PATCH_PER_CHANNEL = 16,
  AIGPU_PATCH_INDEX = 32
};

enum {
  AIGPU_PATCH_SUM,
  AIGPU_PATCH_MEAN,
  AIGPU_PATCH_ENERGY
};

/* The window always describes the original image and uses zero output
 * padding. Images are [B,C,*L] or [B,*L,C]. Flatten kernel taps and
 * output sites in row-major order to K and R. Patches are [B,C,K,R]
 * or [B,C,R,K] with TAP_LAST. ENABLED is a binary byte mask [B,R].
 *
 * Extraction gathers a weighted image value into each patch slot.
 * FOLD overlap-adds weighted patch values into the image. SUM gives
 * the exact linear transpose. MEAN divides by the number of active
 * contributions. ENERGY divides by epsilon plus their squared weight
 * sum. A zero divisor returns zero with a zero derivative. Omitted
 * weights are one. Only FOLD accepts MEAN or ENERGY. */
typedef struct aigpu_patch_shape {
  aigpu_spatial_window window;
  uint32_t batches;
  uint32_t channels;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t normalization;
  float epsilon;
} aigpu_patch_shape;

typedef struct aigpu_patch_sizes {
  uint32_t output[3];  /* spatial dimensions of the patch grid in either direction */
  uint32_t indexed;
  uint64_t elements[AIGPU_PATCH_COUNT];
  uint64_t result_elements;
  uint64_t index_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_patch_sizes;

/* Contiguous finite FP32 values. Supply upstream with the result shape
 * exactly when gradients are requested. Set absent pointers to NULL.
 * Destinations must not overlap any source or one another. */
typedef struct aigpu_patch_arrays {
  const float* inputs[AIGPU_PATCH_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_PATCH_COUNT];
} aigpu_patch_arrays;

AIGPU_PATCH_API int32_t aigpu_patch_requirements(const aigpu_patch_shape* shape,
                                               aigpu_patch_sizes* sizes);

AIGPU_PATCH_API int32_t aigpu_patch_host(const aigpu_patch_shape* shape,
                                       const aigpu_patch_arrays* arrays, uint32_t workers);

AIGPU_PATCH_API int32_t aigpu_patch_run(void* handle, const aigpu_patch_shape* shape,
                                      const aigpu_patch_arrays* arrays);

#undef AIGPU_PATCH_API

#ifdef __cplusplus
}
#endif
#endif

// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_GRID_H
#define AIGPU_DNN_GRID_H

#include "../../aigpu_flash/native.h"
#include "../spatial/sampling.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_GRID_API __attribute__((visibility("default")))
#else
#define AIGPU_GRID_API
#endif

enum {
  AIGPU_GRID_X,
  AIGPU_GRID_FIELD,
  AIGPU_GRID_MATRIX,
  AIGPU_GRID_FILL,
  AIGPU_GRID_COUNT
};

enum {
  AIGPU_GRID_NEAREST,
  AIGPU_GRID_LINEAR,
  AIGPU_GRID_CUBIC
};

enum {
  AIGPU_GRID_CHANNEL_LAST = 1,
  AIGPU_GRID_ENABLED = 2,
  AIGPU_GRID_ALIGN_CORNERS = 4,
  AIGPU_GRID_OFFSET = 8,
  AIGPU_GRID_PIXEL = 16,
  AIGPU_GRID_SHARED_FIELD = 32,
  AIGPU_GRID_SHARED_MATRIX = 64
};

/* X [B,C,*input] or [B,*input,C] with CHANNEL_LAST. Other operands
 * are optional, selected by 1u << index. The gradients mask uses the
 * same indices. FIELD [B,*output,D] has D=rank components ordered
 * innermost to outermost (x,y,z). MATRIX [B,D,D+1] maps normalized
 * output coordinates to normalized input coordinates, including a
 * final translation column. Each SHARED flag omits its batch axis.
 *
 * With no FIELD, apply MATRIX or the identity. Otherwise FIELD holds
 * absolute normalized sampling coordinates. OFFSET adds FIELD to
 * the affine or identity map instead. It is required to combine both
 * operands. PIXEL expresses FIELD in input pixels, either positions
 * or displacements. ALIGN_CORNERS places normalized -1 and 1 on the
 * centers of the extreme samples, rather than their outside edges.
 * FILL [C] replaces the zero value of AIGPU_SPATIAL_ZERO padding.
 * ENABLED supplies a binary byte mask [B,*output]. */
typedef struct aigpu_grid_shape {
  aigpu_spatial_pair shape;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t mode;
  uint32_t boundary;
} aigpu_grid_shape;

typedef struct aigpu_grid_sizes {
  uint64_t elements[AIGPU_GRID_COUNT];
  uint64_t result_elements;
  uint64_t stencil_bytes;
  uint64_t scatter_bytes;
  uint64_t coordinate_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_grid_sizes;

/* Finite contiguous FP32 arrays. The result has X's channel order
 * and the requested output spatial extent. Provide its matching
 * upstream exactly for derivatives. Destinations must be disjoint
 * from every other array. Set absent pointers to NULL. */
typedef struct aigpu_grid_arrays {
  const float* inputs[AIGPU_GRID_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_GRID_COUNT];
} aigpu_grid_arrays;

AIGPU_GRID_API int32_t aigpu_grid_requirements(const aigpu_grid_shape* shape,
                                             aigpu_grid_sizes* sizes);

AIGPU_GRID_API int32_t aigpu_grid_host(const aigpu_grid_shape* shape,
                                     const aigpu_grid_arrays* arrays, uint32_t workers);

AIGPU_GRID_API int32_t aigpu_grid_run(void* handle, const aigpu_grid_shape* shape,
                                    const aigpu_grid_arrays* arrays);

enum {
  AIGPU_AFFINE_GRID_MATRIX,
  AIGPU_AFFINE_GRID_FIELD,
  AIGPU_AFFINE_GRID_COUNT
};

/* Standalone normalized coordinate generation. MATRIX is mandatory.
 * An optional FIELD adds a normalized displacement. Result and upstream
 * are [B,*output,D]. MATRIX and FIELD layouts and selection bits follow
 * the grid API with the operand indices above. Valid controls are
 * ENABLED, ALIGN_CORNERS, SHARED_MATRIX and SHARED_FIELD. Disabled
 * locations produce zeros. */
typedef struct aigpu_affine_grid_shape {
  uint32_t rank;
  uint32_t output[3];
  uint32_t batches;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
} aigpu_affine_grid_shape;

typedef struct aigpu_affine_grid_sizes {
  uint64_t elements[AIGPU_AFFINE_GRID_COUNT];
  uint64_t result_elements;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_affine_grid_sizes;

typedef struct aigpu_affine_grid_arrays {
  const float* inputs[AIGPU_AFFINE_GRID_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_AFFINE_GRID_COUNT];
} aigpu_affine_grid_arrays;

AIGPU_GRID_API int32_t aigpu_affine_grid_requirements(const aigpu_affine_grid_shape* shape,
                                                    aigpu_affine_grid_sizes* sizes);

AIGPU_GRID_API int32_t aigpu_affine_grid_host(const aigpu_affine_grid_shape* shape,
                                            const aigpu_affine_grid_arrays* arrays, uint32_t workers);

AIGPU_GRID_API int32_t aigpu_affine_grid_run(void* handle, const aigpu_affine_grid_shape* shape,
                                           const aigpu_affine_grid_arrays* arrays);

#undef AIGPU_GRID_API

#ifdef __cplusplus
}
#endif
#endif

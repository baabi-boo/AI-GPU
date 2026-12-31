// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_ROI_H
#define AIGPU_DNN_ROI_H

#include "../../aigpu_flash/native.h"
#include "../spatial/window.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_ROI_API __attribute__((visibility("default")))
#else
#define AIGPU_ROI_API
#endif

/* X and BOXES are required. Set 1u << index in optional for other
 * operands and in gradients for each requested derivative. D is the
 * rank, P the pooled shape, R the number of regions and G the number
 * of contiguous field groups in the output channel dimension. */
enum {
  AIGPU_ROI_X,         /* [B,C,*input] or [B,*input,C] */
  AIGPU_ROI_BOXES,     /* [R,1+2*D] or [R,6] */
  AIGPU_ROI_OFFSET,    /* [R,G,D,*P] */
  AIGPU_ROI_WEIGHT,    /* [R,G,*P] */
  AIGPU_ROI_COUNT
};

enum {
  AIGPU_ROI_ALIGN_AVERAGE,
  AIGPU_ROI_ALIGN_MAX,
  AIGPU_ROI_POOL_MAX,
  AIGPU_ROI_POOL_AVERAGE
};

enum {
  AIGPU_ROI_CHANNEL_LAST = 1,
  AIGPU_ROI_ENABLED = 2,
  AIGPU_ROI_ALIGNED = 4,
  AIGPU_ROI_POSITION_SENSITIVE = 8,
  AIGPU_ROI_ROTATED = 16,
  AIGPU_ROI_CLOCKWISE = 32,
  AIGPU_ROI_DEGREES = 64,
  AIGPU_ROI_TABLE = 128,
  AIGPU_ROI_SIGMOID = 256
};

/* For alignment, extend pixels with AIGPU_SPATIAL_* or use this
 * convention: zero beyond [-1,length] and edge values inside it.
 * Quantized pooling always clips bins to the input and requires
 * this boundary value. */
enum { AIGPU_ROI_CLIP = 4 };

/* Spatial extents, sampling counts and scales use outermost axis
 * first. Unused entries are zero. Boxes start with an integer batch
 * index. The next D values are lower corners in x,y,z order (the
 * innermost axis first), followed by upper corners in the same order.
 * A rotated 2D box is [batch,cx,cy,width,height,angle]. Angles are
 * counterclockwise radians by default. Rotations act after scaling.
 *
 * ALIGN samples multilinear values at sub-bin centers. ALIGNED shifts
 * coordinates by -.5. Otherwise each scaled width is at least one.
 * A zero samples[d] selects ceil(width[d]/pooled[d]). sample_limit
 * is a mandatory upper bound on the product of samples per bin.
 * TABLE retains stencils in that capacity. Optional offset vectors
 * in x,y,z order are scaled by offset_scale and the box widths and
 * applied before rotation. Use positive offset_scale only with OFFSET.
 *
 * POOL rounds endpoints to nearest with ties away from zero, includes
 * the upper pixel and partitions the integer extent into clipped bins.
 * It requires zero samples and sample_limit. POOL does not accept
 * rotated boxes, offsets, TABLE, ALIGNED or a box derivative.
 *
 * In all modes WEIGHT multiplies the pooled value, with optional
 * sigmoid. POSITION_SENSITIVE selects input channel output_channel *
 * product(P) + flattened_bin. Otherwise output channels equal C. */
typedef struct aigpu_roi_shape {
  uint32_t rank;
  uint32_t input[3];
  uint32_t pooled[3];
  uint32_t samples[3];
  uint32_t batches;
  uint32_t channels;
  uint32_t regions;
  uint32_t groups;
  uint32_t optional;
  uint32_t gradients;
  uint32_t controls;
  uint32_t mode;
  uint32_t boundary;
  uint32_t sample_limit;
  float spatial_scale[3];
  float offset_scale;
} aigpu_roi_shape;

typedef struct aigpu_roi_sizes {
  uint32_t output_channels;
  uint32_t box_columns;
  uint64_t elements[AIGPU_ROI_COUNT];
  uint64_t result_elements;
  uint64_t table_bytes;
  uint64_t winner_bytes;
  uint64_t scatter_bytes;
  uint64_t reduction_bytes;
  uint64_t workspace_bytes;
  uint64_t staging_bytes;
  uint64_t device_bytes;
} aigpu_roi_sizes;

/* All numeric planes are contiguous finite FP32. Enabled is an
 * optional [regions] byte array containing zero or one. Disabled
 * boxes produce zero and may use sentinel geometry. Result and
 * upstream use [regions,output_channels,*P] or channels last.
 * Supply upstream exactly with selected derivatives. Use NULL for
 * absent planes and disjoint buffers for every destination. */
typedef struct aigpu_roi_arrays {
  const float* inputs[AIGPU_ROI_COUNT];
  const float* upstream;
  const uint8_t* enabled;
  float* result;
  float* derivatives[AIGPU_ROI_COUNT];
} aigpu_roi_arrays;

AIGPU_ROI_API int32_t aigpu_roi_requirements(const aigpu_roi_shape* shape, aigpu_roi_sizes* sizes);

AIGPU_ROI_API int32_t aigpu_roi_host(const aigpu_roi_shape* shape, const aigpu_roi_arrays* arrays,
                                    uint32_t workers);

AIGPU_ROI_API int32_t aigpu_roi_run(void* handle, const aigpu_roi_shape* shape,
                                   const aigpu_roi_arrays* arrays);

#undef AIGPU_ROI_API
#ifdef __cplusplus
}
#endif
#endif

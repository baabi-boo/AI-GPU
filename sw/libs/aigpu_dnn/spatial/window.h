// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_SPATIAL_WINDOW_H
#define AIGPU_DNN_SPATIAL_WINDOW_H

#include <stdint.h>

enum {
  AIGPU_SPATIAL_ZERO,
  AIGPU_SPATIAL_EDGE,
  AIGPU_SPATIAL_REFLECT,
  AIGPU_SPATIAL_CIRCULAR
};

/* One to three axes in outer-to-inner order. Use the first 'rank'
 * entries of every array. Set all unused entries and reserved to zero.
 * Reflection excludes the edge. It requires each nonzero pad width to
 * be strictly smaller than the unpadded extent. Output padding selects
 * a transposed shape and must be strictly smaller than stride. */
typedef struct aigpu_spatial_window {
  uint32_t rank;
  uint32_t boundary;
  uint32_t input[3];
  uint32_t kernel[3];
  uint32_t stride[3];
  uint32_t dilation[3];
  uint32_t before[3];
  uint32_t after[3];
  uint32_t output_padding[3];
  uint32_t reserved;
} aigpu_spatial_window;

#endif

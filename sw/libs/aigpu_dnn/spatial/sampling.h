// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_DNN_SPATIAL_SAMPLING_H
#define AIGPU_DNN_SPATIAL_SAMPLING_H

#include <stdint.h>

/* Contiguous images with one, two or three spatial dimensions from
 * outermost to innermost. All active extents are positive. Set the
 * remaining entries to zero. Both images use the same channel layout. */
typedef struct aigpu_spatial_pair {
  uint32_t rank;
  uint32_t input[3];
  uint32_t output[3];
  uint32_t batches;
  uint32_t channels;
} aigpu_spatial_pair;

#endif

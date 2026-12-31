// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_QUANT_DELAYED_H
#define AIGPU_QUANT_DELAYED_H

#include "../../aigpu_flash/native.h"

#ifdef __cplusplus
extern "C" {
#endif

#if defined(__GNUC__)
#define AIGPU_Q_API __attribute__((visibility("default")))
#else
#define AIGPU_Q_API
#endif

enum {
  AIGPU_Q_E4M3FN,
  AIGPU_Q_E5M2,
  AIGPU_Q_MXE4M3FN,
  AIGPU_Q_MXE5M2,
  AIGPU_Q_MXE3M2,
  AIGPU_Q_MXE2M3,
  AIGPU_Q_MXFP4,
  AIGPU_Q_NVFP4,
  AIGPU_Q_INT8,
  AIGPU_Q_INT4,
  AIGPU_Q_FP16,
  AIGPU_Q_BF16
};

enum {
  AIGPU_Q_CURRENT,
  AIGPU_Q_DELAYED_MAX,
  AIGPU_Q_DELAYED_LAST,
  AIGPU_Q_DELAYED_RMS,
  AIGPU_Q_FIXED
};

enum {
  AIGPU_Q_COLUMNS = 1,
  AIGPU_Q_RESTORE = 2,
  AIGPU_Q_RESTORE_COLUMNS = 4,
  AIGPU_Q_POWER_OF_TWO = 8
};

/* C-contiguous FP32 input. A positive history length and interval are
 * required. History length and peer count are each bounded by 4096.
 * CURRENT recalibrates before every cast and requires interval=1.
 * DELAYED modes recompute after every interval calls from the most
 * recent history window including the current peak. A cold scale of
 * zero enables immediate calibration on the first call. FIXED takes
 * a positive explicit scale with interval=1. A zero reference never
 * changes an existing positive scale. Zero scale bounds request the
 * widest safe range. Margin is 0..31 binary exponents of headroom. */
typedef struct aigpu_q_shape {
  uint32_t rows;
  uint32_t cols;
  uint32_t format;
  uint32_t mode;
  uint32_t flags;
  uint32_t history;
  uint32_t interval;
  uint32_t margin;
  uint32_t peers;
  uint32_t reserved;
  float minimum;
  float maximum;
} aigpu_q_shape;

/* Data and block-scale bytes are reported separately. Row payloads
 * restart at each row and column payloads restart at each column.
 * Each reconstruction and the input have elements entries. */
typedef struct aigpu_q_sizes {
  uint64_t elements;
  uint64_t row_bytes;
  uint64_t row_scales;
  uint64_t column_bytes;
  uint64_t column_scales;
  uint64_t workspace_bytes;
  uint64_t device_bytes;
  uint32_t bits;
  uint32_t block;
  float minimum;
  float maximum;
} aigpu_q_sizes;

/* Maintain this state and its history vector across calls with the
 * same recipe. Initialize both to zero or set an admissible initial
 * scale. The next observation replaces history[steps % history_length].
 * Save both objects when checkpointing. */
typedef struct aigpu_q_state {
  uint64_t steps;
  float scale;
  uint32_t reserved;
} aigpu_q_state;

typedef struct aigpu_q_metrics {
  uint64_t clipped;
  uint64_t underflow;
  uint64_t zeros;
  uint64_t saturated_scales;
  float peak;
  float max_error;
} aigpu_q_metrics;

/* Reconstruct the current payload with used_scale. State.scale is the
 * scale for a following call. The observed peak is the maximum of the
 * local absolute peak and all supplied peer peaks. */
typedef struct aigpu_q_summary {
  aigpu_q_metrics rows;
  aigpu_q_metrics columns;
  float observed;
  float reference;
  float used_scale;
  float next_scale;
} aigpu_q_summary;

/* Nonempty, disjoint arrays. Omitted pointers must be NULL. Provide
 * scales only for block formats. COLUMNS emits a second encoding from
 * the same values with independent blocks along the other dimension.
 * Both optional reconstructions have the original row-major layout. */
typedef struct aigpu_q_arrays {
  const float* input;
  const float* peers;
  float* history;
  aigpu_q_state* state;
  uint8_t* rows;
  uint8_t* row_scales;
  uint8_t* columns;
  uint8_t* column_scales;
  float* restored;
  float* restored_columns;
  aigpu_q_summary* summary;
} aigpu_q_arrays;

AIGPU_Q_API int32_t aigpu_q_requirements(const aigpu_q_shape* shape, aigpu_q_sizes* sizes);

AIGPU_Q_API int32_t aigpu_q_host(const aigpu_q_shape* shape, const aigpu_q_arrays* arrays,
                                 uint32_t workers);

AIGPU_Q_API int32_t aigpu_q_run(void* handle, const aigpu_q_shape* shape,
                                const aigpu_q_arrays* arrays);

#undef AIGPU_Q_API

#ifdef __cplusplus
}
#endif
#endif

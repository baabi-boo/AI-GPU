// SPDX-License-Identifier: Apache-2.0
#include "aigpu_quant/delayed/native.h"

#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#define CHECK(test) do { \
  if (!(test)) { \
    fprintf(stderr, "%s:%d: %s (%s)\n", __FILE__, __LINE__, #test, aigpu_flash_error()); \
    return 1; \
  } \
} while (0)

static int delayed(void) {
  _Static_assert(sizeof(aigpu_q_shape) == 48, "delayed shape");
  _Static_assert(sizeof(aigpu_q_sizes) == 72, "workspace sizes");
  _Static_assert(sizeof(aigpu_q_state) == 16, "delayed state");
  _Static_assert(sizeof(aigpu_q_summary) == 96, "delayed summary");
  _Static_assert(offsetof(aigpu_q_arrays, summary) == 10 * sizeof(void*), "summary pointer ABI");
  aigpu_q_shape shape = {
    .rows = 1, .cols = 5, .format = AIGPU_Q_E4M3FN, .mode = AIGPU_Q_DELAYED_MAX,
    .flags = AIGPU_Q_RESTORE, .history = 2, .interval = 2, .peers = 1
  };
  aigpu_q_sizes sizes;
  CHECK(aigpu_q_requirements(NULL, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_requirements(&shape, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_requirements(&shape, &sizes) == AIGPU_FLASH_OK);
  CHECK(sizes.elements == 5 && sizes.row_bytes == 5 && sizes.bits == 8 && sizes.block == 1);
  CHECK(!sizes.row_scales && !sizes.column_bytes && !sizes.column_scales);
  CHECK(sizes.workspace_bytes == 24 + 32 + 3*4);
  CHECK(sizes.device_bytes == sizes.workspace_bytes + 5*9);

  float x[] = {1, 2, 224, -448, 0};
  float peers[] = {448};
  float history[2] = {0};
  float output[5];
  uint8_t codes[5];
  aigpu_q_state state = {0};
  aigpu_q_summary summary;
  aigpu_q_arrays arrays = {
    .input = x, .peers = peers, .history = history, .state = &state,
    .rows = codes, .restored = output, .summary = &summary
  };
  CHECK(aigpu_q_run(NULL, &shape, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_host(&shape, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_host(&shape, &arrays, 0) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_q_host(&shape, &arrays, 5) == AIGPU_FLASH_OK);
  CHECK(state.steps == 1 && state.scale == 1);
  CHECK(history[0] == 448 && history[1] == 0);
  CHECK(summary.rows.zeros == 1 && summary.rows.peak == 448 && summary.rows.max_error == 0);
  CHECK(!summary.rows.clipped && !summary.rows.underflow && !summary.rows.saturated_scales);
  CHECK(summary.used_scale == 1 && summary.next_scale == 1);
  CHECK(codes[0] == 56 && codes[1] == 64 && codes[2] == 118 && codes[3] == 254 && codes[4] == 0);
  CHECK(!memcmp(output, x, sizeof(x)));
  peers[0] = 896;
  CHECK(aigpu_q_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(state.steps == 2 && state.scale == 2 && history[1] == 896);
  CHECK(summary.used_scale == 1 && summary.next_scale == 2 && summary.observed == 896);
  peers[0] = 0;
  CHECK(aigpu_q_host(&shape, &arrays, 3) == AIGPU_FLASH_OK);
  CHECK(summary.used_scale == 2 && summary.reference == 896);
  CHECK(codes[0] == 48 && codes[1] == 56 && codes[2] == 110 && codes[3] == 246);
  CHECK(!memcmp(output, x, sizeof(x)));

  x[4] = INFINITY;
  codes[0] = 42;
  output[0] = 7;
  summary.observed = 99;
  CHECK(aigpu_q_host(&shape, &arrays, 6) == AIGPU_FLASH_NUMERIC);
  CHECK(state.steps == 3 && state.scale == 2 && history[1] == 896);
  CHECK(codes[0] == 42 && output[0] == 7 && summary.observed == 99);
  x[4] = 0;
  CHECK(aigpu_q_host(&shape, &arrays, 6) == AIGPU_FLASH_OK);
  CHECK(summary.used_scale == 2 && state.scale == 1 && history[1] == 448);
  arrays.restored = x;
  CHECK(aigpu_q_host(&shape, &arrays, 1) == AIGPU_FLASH_INVALID);
  return 0;
}

static int block_formats(void) {
  aigpu_q_shape shape = {
    .rows = 1, .cols = 3, .format = AIGPU_Q_MXFP4, .mode = AIGPU_Q_FIXED,
    .flags = AIGPU_Q_COLUMNS | AIGPU_Q_RESTORE | AIGPU_Q_RESTORE_COLUMNS,
    .history = 1, .interval = 1
  };
  float x[] = {1, 2, 6};
  float history = 0, restored[3], restored_columns[3];
  uint8_t rows[16], row_scales[1], columns[48], col_scales[3];
  aigpu_q_state state = {.scale = 1};
  aigpu_q_summary summary;
  aigpu_q_arrays arrays = {
    .input = x, .history = &history, .state = &state,
    .rows = rows, .row_scales = row_scales, .columns = columns, .column_scales = col_scales,
    .restored = restored, .restored_columns = restored_columns, .summary = &summary
  };
  memset(rows, 0xa5, sizeof(rows));
  memset(columns, 0xa5, sizeof(columns));
  CHECK(aigpu_q_host(&shape, &arrays, 2) == AIGPU_FLASH_OK);
  CHECK(rows[0] == 0x42 && rows[1] == 7 && row_scales[0] == 127);
  CHECK(col_scales[0] == 125 && col_scales[1] == 126 && col_scales[2] == 127);
  CHECK(columns[0] == 6 && columns[16] == 6 && columns[32] == 7);
  for (int i = 0; i < 48; ++i) {
    CHECK(i % 16 == 0 || columns[i] == 0);
    CHECK(i < 2 || i >= 16 || rows[i] == 0);
  }
  CHECK(!memcmp(restored, x, sizeof(x)) && !memcmp(restored_columns, x, sizeof(x)));
  shape.format = AIGPU_Q_NVFP4;
  state.steps = 0;
  history = 0;
  CHECK(aigpu_q_host(&shape, &arrays, 5) == AIGPU_FLASH_OK);
  CHECK(rows[0] == 0x42 && rows[1] == 7 && row_scales[0] == 56);
  CHECK(col_scales[0] == 35 && col_scales[1] == 43 && col_scales[2] == 56);
  CHECK(columns[0] == 7 && columns[8] == 7 && columns[16] == 7);
  CHECK(restored_columns[0] == 1.03125f && restored_columns[1] == 2.0625f && restored_columns[2] == 6);
  CHECK(summary.rows.max_error == 0 && summary.columns.max_error == .0625f);
  return 0;
}

int main(void) {
  CHECK(!delayed() && !block_formats());
  puts("C17 delayed calibration, recovery and dual MXFP4/NVFP4 byte layouts passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/resize/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void aligned(void) {
  aigpu_resize_shape s = {{1, {3}, {5}, 1, 1}, 6, 7,
                          AIGPU_RESIZE_ALIGN_CORNERS | AIGPU_RESIZE_ENABLED, AIGPU_RESIZE_LINEAR};
  float x[] = {1, 7, 3}, gain = -2, bias = 1;
  float y[5], dx[3], dg, db, dy[] = {1, 2, 3, 4, 5};
  uint8_t mask[] = {1, 1, 0, 1, 1};
  aigpu_resize_arrays a = {{x, &gain, &bias}, dy, mask, y, {dx, &dg, &db}};
  aigpu_resize_sizes n;
  assert(!aigpu_resize_requirements(&s, &n));
  assert(!n.order[0] && n.order[1] == UINT32_MAX && n.order[2] == UINT32_MAX && !n.reserved);
  assert(n.filter_bytes == 160 && n.inverse_bytes == 48 && !n.intermediate_bytes);
  assert(n.workspace_bytes == 248 && n.result_elements == 5 && n.device_bytes == 333);
  assert(!aigpu_resize_host(&s, &a, 2));
  assert(y[0] == -1 && y[1] == -7 && !y[2] && y[3] == -9 && y[4] == -5);
  assert(dx[0] == -4 && dx[1] == -6 && dx[2] == -14);
  assert(dg == 44 && db == 12);
  a.derivatives[AIGPU_RESIZE_BIAS] = &dg;
  assert(aigpu_resize_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  a.derivatives[AIGPU_RESIZE_BIAS] = &db;
  mask[2] = 255;
  assert(aigpu_resize_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  mask[2] = 0;
  dy[2] = NAN;
  assert(aigpu_resize_host(&s, &a, 1) == AIGPU_FLASH_NUMERIC);
  dy[2] = 0;
  gain = FLT_MAX;
  assert(aigpu_resize_host(&s, &a, 1) == AIGPU_FLASH_NUMERIC);
  assert(dg == 44 && db == 12 && y[4] == -5 && dx[1] == -6);
}

static void downsample(void) {
  aigpu_resize_shape s = {{1, {6}, {3}, 1, 1}, 0, 1, 0, AIGPU_RESIZE_NEAREST};
  float x[] = {1, 2, 3, 4, 5, 6};
  float y[3], dx[6], dy[] = {2, 3, 4};
  aigpu_resize_arrays a = {{x}, dy, NULL, y, {dx}};
  assert(!aigpu_resize_host(&s, &a, 2));
  assert(y[0] == 1 && y[1] == 3 && y[2] == 5);
  assert(dx[0] == 2 && !dx[1] && dx[2] == 3 && !dx[3] && dx[4] == 4 && !dx[5]);
  s.mode = AIGPU_RESIZE_NEAREST_EXACT;
  assert(!aigpu_resize_host(&s, &a, 7));
  assert(y[0] == 2 && y[1] == 4 && y[2] == 6);
  assert(!dx[0] && dx[1] == 2 && !dx[2] && dx[3] == 3 && !dx[4] && dx[5] == 4);
  s.mode = AIGPU_RESIZE_LINEAR;
  s.controls = AIGPU_RESIZE_ANTIALIAS;
  assert(!aigpu_resize_host(&s, &a, 3));
  assert(fabs(y[0] - 12./7) < 1e-6 && y[1] == 3.5f && fabs(y[2] - 37./7) < 1e-6);
  s.shape.output[0] = 1;
  s.controls = AIGPU_RESIZE_ALIGN_CORNERS;
  assert(!aigpu_resize_host(&s, &a, 3));
  assert(y[0] == 1 && dx[0] == 2 && !dx[1] && !dx[5]);
}

static void identity(void) {
  aigpu_resize_shape s = {{3, {2, 1, 2}, {2, 1, 2}, 1, 1}, 0, 1, 0, AIGPU_RESIZE_LANCZOS3};
  float x[] = {1e30f, -1e-30f, 3.125f, 0}, y[4], dx[4];
  aigpu_resize_arrays a = {{x}, x, NULL, y, {dx}};
  assert(!aigpu_resize_host(&s, &a, 3));
  for (size_t i = 0; i < 4; ++i) {
    assert(y[i] == x[i] && dx[i] == x[i]);
  }
  s.mode = AIGPU_RESIZE_CUBIC;
  s.controls = AIGPU_RESIZE_ANTIALIAS;
  assert(!aigpu_resize_host(&s, &a, 1));
  assert(y[1] == x[1] && dx[1] == x[1]);
}

int main(void) {
  aligned();
  downsample();
  identity();
  puts("C17 resize, exact nearest taps, masks, antialiasing and cardinal filters passed");
  return 0;
}

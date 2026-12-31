// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/grid/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void identity(void) {
  aigpu_affine_grid_shape s = {2, {1, 3}, 1, 0, 1, AIGPU_GRID_ALIGN_CORNERS};
  float matrix[] = {1, 0, 0, 0, 1, 0};
  float dy[] = {1, 2, 3, 4, 5, 6};
  float dm[6], image[6];
  aigpu_affine_grid_arrays a = {{matrix}, dy, NULL, image, {dm}};
  assert(!aigpu_affine_grid_host(&s, &a, 3));
  assert(image[0] == -1 && image[2] == 0 && image[4] == 1);
  assert(!image[1] && !image[3] && !image[5]);
  assert(dm[0] == 4 && !dm[1] && dm[2] == 9 && dm[3] == 4 && !dm[4] && dm[5] == 12);

  aigpu_grid_shape g = {{2, {1, 3}, {1, 3}, 1, 1}, 2, 3,
                        AIGPU_GRID_ALIGN_CORNERS, AIGPU_GRID_LINEAR, AIGPU_SPATIAL_ZERO};
  float x[] = {1, 3, 7}, result[3], dx[3], df[6];
  aigpu_grid_arrays b = {{x, image}, dy, NULL, result, {dx, df}};
  assert(!aigpu_grid_host(&g, &b, 1));
  assert(result[0] == 1 && result[1] == 3 && result[2] == 7);
  assert(dx[0] == 1 && dx[1] == 2 && dx[2] == 3);
  assert(df[0] == 2 && df[2] == 8 && df[4] == -21);
  assert(!df[1] && !df[3] && !df[5]);

  g.optional = 4;
  g.gradients = 5;
  b.inputs[AIGPU_GRID_FIELD] = NULL;
  b.inputs[AIGPU_GRID_MATRIX] = matrix;
  b.derivatives[AIGPU_GRID_FIELD] = NULL;
  b.derivatives[AIGPU_GRID_MATRIX] = dm;
  assert(!aigpu_grid_host(&g, &b, 1));
  assert(dm[0] == -23 && !dm[1] && dm[2] == -11 && !dm[3] && !dm[4] && !dm[5]);
}

static void fill(void) {
  aigpu_grid_shape s = {{1, {2}, {4}, 1, 1}, 10, 11,
                        AIGPU_GRID_PIXEL | AIGPU_GRID_ENABLED, AIGPU_GRID_LINEAR, AIGPU_SPATIAL_ZERO};
  float x[] = {2, 8}, field[] = {-.25f, .5f, 1.5f, FLT_MAX}, bias = -2;
  float dy[] = {4, 7, 2, 3}, y[4], dx[2], df[4], db;
  uint8_t enabled[] = {1, 0, 1, 1};
  aigpu_grid_arrays a = {{x, field, NULL, &bias}, dy, enabled, y, {dx, df, NULL, &db}};
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y[0] == 1 && y[1] == 0 && y[2] == 3 && y[3] == bias);
  assert(dx[0] == 3 && dx[1] == 1 && db == 5);
  assert(df[0] == 16 && !df[1] && df[2] == -20 && !df[3]);
  dy[2] = FLT_MAX;
  assert(aigpu_grid_host(&s, &a, 4) == AIGPU_FLASH_NUMERIC);
  assert(db == 5 && dx[0] == 3 && y[0] == 1 && df[2] == -20);
  enabled[2] = 8;
  assert(aigpu_grid_host(&s, &a, 4) == AIGPU_FLASH_INVALID);
  enabled[2] = 0;
  field[2] = INFINITY;
  assert(aigpu_grid_host(&s, &a, 4) == AIGPU_FLASH_NUMERIC);
  field[2] = 0;
  a.derivatives[AIGPU_GRID_X] = y;
  assert(aigpu_grid_host(&s, &a, 4) == AIGPU_FLASH_INVALID);
}

static void nearest(void) {
  aigpu_grid_shape s = {{1, {4}, {6}, 1, 1}, 2, 2,
                        AIGPU_GRID_PIXEL, AIGPU_GRID_NEAREST, AIGPU_SPATIAL_ZERO};
  float x[] = {1, 2, 3, 4}, grid[] = {-.5f, .5f, 1.5f, 2.5f, 3.5f, -1.5f};
  float dy[] = {1, 2, 3, 4, 5, 6}, dg[6], y[6];
  aigpu_grid_arrays a = {{x, grid}, dy, NULL, y, {NULL, dg}};
  assert(!aigpu_grid_host(&s, &a, 13));
  assert(y[0] == 1 && y[1] == 1 && y[2] == 3 && y[3] == 3 && !y[4] && !y[5]);
  for (size_t i = 0; i < 6; ++i) {
    assert(!dg[i]);
  }
  s.boundary = AIGPU_SPATIAL_REFLECT;
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y[0] == 1 && y[4] == 4 && y[5] == 1);
  s.controls |= AIGPU_GRID_ALIGN_CORNERS;
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y[0] == 1 && y[4] == 3 && y[5] == 3);
}

static void tiny_offset(void) {
  aigpu_grid_shape s = {{1, {2}, {1}, 1, 1}, 2, 2, AIGPU_GRID_PIXEL,
                        AIGPU_GRID_LINEAR, AIGPU_SPATIAL_REFLECT};
  float x[] = {0, 0x1p70f}, field = 0x1p-70f;
  float dy = 1, y, df;
  aigpu_grid_arrays a = {{x, &field}, &dy, NULL, &y, {NULL, &df}};
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y == 1 && df == 0x1p70f);
  s.controls |= AIGPU_GRID_ALIGN_CORNERS;
  field = -field;
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y == 1 && df == -0x1p70f);
  s.mode = AIGPU_GRID_CUBIC;
  s.controls = AIGPU_GRID_PIXEL;
  s.boundary = AIGPU_SPATIAL_EDGE;
  field = -field;
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y == .75f && df == .75f * 0x1p70f);
  field = -field;
  assert(!aigpu_grid_host(&s, &a, 1));
  assert(y == -.75f && df == .75f * 0x1p70f);
}

static void constant(void) {
  aigpu_grid_shape s = {{1, {4}, {3}, 1, 1}, 2, 2, 0, AIGPU_GRID_CUBIC, AIGPU_SPATIAL_EDGE};
  float x[] = {1e30f, 1e30f, 1e30f, 1e30f}, field[] = {-.37f, .812f, FLT_MAX};
  float dy[] = {1e30f, 1e30f, 1e30f}, y[3], df[3];
  aigpu_grid_arrays a = {{x, field}, dy, NULL, y, {NULL, df}};
  for (uint32_t mode = AIGPU_SPATIAL_EDGE; mode <= AIGPU_SPATIAL_CIRCULAR; ++mode) {
    s.boundary = mode;
    assert(!aigpu_grid_host(&s, &a, 2));
    for (size_t i = 0; i < 3; ++i) {
      assert(y[i] == x[0] && df[i] == 0);
    }
  }
}

int main(void) {
  identity();
  fill();
  nearest();
  tiny_offset();
  constant();
  puts("C17 affine coordinates, displacements, tie-breaking and constant-field derivatives passed");
  return 0;
}

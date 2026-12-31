// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/conv/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static aigpu_conv_shape line(void) {
  const aigpu_spatial_window w = {
    .rank = 1, .input = {3}, .kernel = {2}, .stride = {1}, .dilation = {1},
  };
  return (aigpu_conv_shape){w, 1, 1, 1, 1, 28, 31, 0, AIGPU_CONV_IDENTITY, .5f, -2};
}

static void fused(void) {
  aigpu_conv_shape s = line();
  float x[] = {1, 2, 3};
  float filter[] = {2, -1};
  float bias = 1;
  float gain = 2;
  float residual[] = {1, 2};
  float dy[] = {2, -3};
  float result[2], dx[3], df[2], db, dg, dr[2];
  aigpu_conv_arrays a = {{x, filter, &bias, &gain, residual}, dy, NULL, result,
                         {dx, df, &db, &dg, dr}};
  aigpu_conv_sizes n;
  assert(!aigpu_conv_requirements(&s, &n));
  assert(!n.indexed && !n.index_bytes && !n.lowered_bytes);
  assert(n.output[0] == 2 && !n.output[1] && !n.output[2]);
  assert(n.result_elements == 2 && n.staging_bytes == 44);
  assert(!aigpu_conv_host(&s, &a, 13));
  assert(result[0] == 0 && result[1] == -1);
  assert(dx[0] == 4 && dx[1] == -8 && dx[2] == 3);
  assert(df[0] == -4 && df[1] == -5);
  assert(db == -2 && dg == -2.5f && dr[0] == -4 && dr[1] == 6);

  uint8_t mask[] = {0, 1};
  a.enabled = mask;
  s.controls = AIGPU_CONV_ENABLED | AIGPU_CONV_INDEX | AIGPU_CONV_LOWER;
  assert(!aigpu_conv_requirements(&s, &n));
  assert(n.indexed && n.index_bytes == (4 + 4 + 4) * 8 && n.lowered_bytes == 32);
  assert(!aigpu_conv_host(&s, &a, 2));
  assert(result[0] == 0 && dr[0] == 0 && dr[1] == 6);
  assert(db == -6 && dg == -4.5f && df[0] == -6 && df[1] == -9);
  assert(dx[0] == 0 && dx[1] == -6 && dx[2] == 3);

  db = 15;
  result[1] = 85;
  mask[0] = 2;
  assert(aigpu_conv_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  mask[0] = 0;
  x[0] = NAN;
  assert(aigpu_conv_host(&s, &a, 1) == AIGPU_FLASH_NUMERIC);
  x[0] = 1;
  a.derivatives[AIGPU_CONV_FILTER] = dx + 2;
  assert(aigpu_conv_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  a.derivatives[AIGPU_CONV_FILTER] = df;
  gain = FLT_MAX;
  assert(aigpu_conv_host(&s, &a, 1) != 0);
  assert(db == 15 && result[1] == 85);
}

static void adjoint(void) {
  aigpu_conv_shape s = line();
  s.optional = 0;
  s.gradients = 3;
  s.alpha = 1;
  s.beta = 0;
  s.controls = AIGPU_CONV_TRANSPOSE;
  s.window.input[0] = 2;
  s.window.stride[0] = 2;
  s.window.output_padding[0] = 1;
  float x[] = {3, 4};
  float w[] = {2, -1};
  float dy[] = {1, 2, 3, 4, 5};
  float y[5], dx[2], dw[2];
  aigpu_conv_arrays a = {{x, w}, dy, NULL, y, {dx, dw}};
  assert(!aigpu_conv_host(&s, &a, 3));
  assert(y[0] == 6 && y[1] == -3 && y[2] == 8 && y[3] == -4 && y[4] == 0);
  assert(dx[0] == 0 && dx[1] == 2 && dw[0] == 15 && dw[1] == 22);
  s.window.before[0] = 1;
  s.window.after[0] = 1;
  s.window.boundary = AIGPU_SPATIAL_EDGE;
  assert(!aigpu_conv_host(&s, &a, 3));
  assert(y[0] == 3 && y[1] == 8 && y[2] == -4);
  assert(dx[0] == 1 && dx[1] == 1 && dw[0] == 11 && dw[1] == 15);
}

static void cancellation(void) {
  aigpu_conv_shape s = line();
  s.gradients = 0;
  s.activation = AIGPU_CONV_RELU;
  float x[] = {1e30f, 1e30f, 1e30f};
  float weights[] = {8, 0};
  float gain = .5f;
  float bias = 7;
  float y[2];
  aigpu_conv_arrays arrays = {{x, weights, &bias, &gain, x}, NULL, NULL, y, {NULL}};
  assert(!aigpu_conv_host(&s, &arrays, 1));
  assert(y[0] == 3.5f && y[1] == 3.5f);
}

int main(void) {
  fused();
  adjoint();
  cancellation();
  puts("C17 convolution fused derivatives, transposed borders, cancellation and errors passed");
  return 0;
}

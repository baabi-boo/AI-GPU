// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/packed/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static void mixed(void) {
  enum { x = AIGPU_ARG_X, w = AIGPU_ARG_WEIGHT, b = AIGPU_ARG_BIAS, g = AIGPU_MM_UPSTREAM };
  const float weights[] = {1.f, -1.f, 2.f, .5f, 1.f, -.5f};
  const float bias[] = {1.f, -1.f};
  const float value[] = {1.f, 2.f, 3.f, -2.f, 1.f, -3.f};
  // Two matrix rows in successive nibbles per column, three independent batches.
  uint8_t packed[] = {0xe1, 0x12, 0xd3, 0xe1, 0x12, 0xd3, 0xe1, 0x12, 0xd3};
  const float scale[] = {1.f, 2.f, .5f};
  float upstream[] = {1.f, -1.f, .5f, 2.f};
  float output[12], dx[18], dw[6], db[2];
  aigpu_mm_shape shape = {0};
  shape.op.rows = 2;
  shape.op.cols = 2;
  shape.op.depth = 3;
  shape.op.alpha = .5f;
  shape.op.optional = 1u << b;
  shape.op.gradients = (1u << x) | (1u << w) | (1u << b);
  shape.types[x] = (aigpu_mm_type){AIGPU_Q_INT4, AIGPU_MM_PACKED | AIGPU_MM_COLUMNS};
  shape.shared = (1u << w) | (1u << b) | (1u << g);
  shape.batches = 3;
  aigpu_mm_sizes sizes;
  assert(aigpu_mm_requirements(&shape, &sizes) == 0);
  assert(sizes.data_bytes[x] == 9 && sizes.multipliers[x] == 3 && !sizes.scale_bytes[x]);
  assert(sizes.data_bytes[w] == sizeof(weights) && sizes.data_bytes[g] == sizeof(upstream));
  assert(sizes.result == 12 && sizes.derivatives[x] == 18 && sizes.derivatives[w] == 6);
  assert(sizes.reduction_bytes == 8 * 32);
  assert(sizes.staging_bytes == sizeof(output) + sizeof(dx) + sizeof(dw) + sizeof(db));
  aigpu_mm_arrays arrays = {0};
  arrays.data[x] = packed;
  arrays.multipliers[x] = scale;
  arrays.data[w] = weights;
  arrays.data[b] = bias;
  arrays.data[g] = upstream;
  arrays.result = output;
  arrays.derivatives[x] = dx;
  arrays.derivatives[w] = dw;
  arrays.derivatives[b] = db;
  assert(aigpu_mm_host(&shape, &arrays, 7) == 0);
  float rw[6] = {0}, rb[2] = {0}, rx[18] = {0};
  for (int batch = 0; batch < 3; ++batch) {
    for (int row = 0; row < 2; ++row) {
      for (int col = 0; col < 2; ++col) {
        int index = row * 2 + col;
        float y = bias[col];
        rb[col] += upstream[index];
        for (int k = 0; k < 3; ++k) {
          int i = row * 3 + k, j = col * 3 + k;
          float a = value[i] * scale[batch];
          y += .5f * a * weights[j];
          rx[batch * 6 + i] += .5f * upstream[index] * weights[j];
          rw[j] += .5f * upstream[index] * a;
        }
        assert(output[4 * batch + index] == y);
      }
    }
  }
  for (int i = 0; i < 18; ++i) {
    assert(dx[i] == rx[i]);
  }
  for (int i = 0; i < 6; ++i) {
    assert(dw[i] == rw[i]);
  }
  for (int i = 0; i < 2; ++i) {
    assert(db[i] == rb[i]);
  }
  assert(aigpu_mm_host(&shape, &arrays, 0) != 0);
  assert(aigpu_mm_run(NULL, &shape, &arrays) != 0);
  assert(aigpu_mm_host(NULL, &arrays, 1) != 0);
  assert(aigpu_mm_host(&shape, NULL, 1) != 0);
  shape.types[b] = (aigpu_mm_type){AIGPU_Q_INT8, AIGPU_MM_PACKED};
  aigpu_mm_sizes prior = sizes;
  assert(aigpu_mm_requirements(&shape, &sizes) != 0);
  assert(!memcmp(&sizes, &prior, sizeof(sizes)));
  assert(aigpu_mm_requirements(&shape, NULL) != 0);
}

static void cancellation(void) {
  aigpu_mm_shape shape = {0};
  shape.op.rows = shape.op.cols = shape.op.depth = 1;
  shape.op.alpha = 1.f;
  shape.op.arithmetic = AIGPU_DOT_FP64;
  shape.op.gradients = 1u << AIGPU_ARG_WEIGHT;
  shape.shared = shape.op.gradients;
  shape.batches = 3;
  float x[] = {1.f, 1.f, 1.f};
  float w = 2.f;
  float g[] = {1.e20f, 1.f, -1.e20f};
  float y[3], dw = 0.f;
  aigpu_mm_arrays arrays = {0};
  arrays.data[AIGPU_ARG_X] = x;
  arrays.data[AIGPU_ARG_WEIGHT] = &w;
  arrays.data[AIGPU_MM_UPSTREAM] = g;
  arrays.derivatives[AIGPU_ARG_WEIGHT] = &dw;
  arrays.result = y;
  assert(aigpu_mm_host(&shape, &arrays, 1) == 0);
  assert(dw == 1.f && y[0] == 2.f && y[1] == 2.f && y[2] == 2.f);
  y[0] = -1.f;
  g[2] = NAN;
  assert(aigpu_mm_host(&shape, &arrays, 1) != 0);
  assert(dw == 1.f && y[0] == -1.f);
  g[0] = g[2] = FLT_MAX;
  assert(aigpu_mm_host(&shape, &arrays, 1) != 0);
  assert(dw == 1.f && y[0] == -1.f);
}

int main(void) {
  mixed();
  cancellation();
  puts("C17 packed mixed matrix, batched gradients and cancellation controls passed");
  return 0;
}

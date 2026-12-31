// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/pool/native.h"
#include "aigpu_dnn/unpool/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void transpose_of_max(void) {
  aigpu_pool_shape pool = {
    .window = {.rank = 1, .input = {5}, .kernel = {3}, .stride = {1}, .dilation = {1}},
    .batches = 1, .channels = 2, .gradients = 1,
    .controls = AIGPU_POOL_CHANNEL_LAST | AIGPU_POOL_ENABLED | AIGPU_POOL_RETURN_INDICES,
    .mode = AIGPU_POOL_MAX
  };
  float x[] = {2, 1, 7, 3, 8, 3, 1, -1, 0, 2};
  uint8_t mask[] = {1, 1, 0};
  float dy[] = {7, 1, 3, 2, 9, 4}, y[6], dx[10];
  int64_t indices[6];
  aigpu_pool_arrays a = {{x}, dy, mask, y, indices, {dx}};
  assert(!aigpu_pool_host(&pool, &a, 3));
  assert(indices[0] == 2 && indices[1] == 1 && indices[2] == 2 && indices[3] == 1);
  assert(indices[4] == -1 && indices[5] == -1);
  aigpu_unpool_shape s = {{1, {3}, {5}, 1, 2}, 0, 1, AIGPU_UNPOOL_CHANNEL_LAST, AIGPU_UNPOOL_SUM};
  float image[10], extracted[6];
  aigpu_unpool_arrays b = {{dy}, indices, x, NULL, image, {extracted}};
  assert(!aigpu_unpool_host(&s, &b, 2));
  for (size_t i = 0; i < 10; ++i) {
    assert(dx[i] == image[i]);
  }
  for (size_t j = 0; j < 6; ++j) {
    assert(y[j] == extracted[j]);
  }
}

static void duplicate(void) {
  aigpu_unpool_shape s = {{1, {4}, {3}, 1, 1}, 2, 3, 0, AIGPU_UNPOOL_MAX};
  float x[] = {7, -99, 7, -10}, fill = 1.5f;
  int64_t sites[] = {1, 1, 1, -1};
  float dy[] = {5, -3, 6}, y[3], dx[4], df;
  aigpu_unpool_arrays a = {{x, &fill}, sites, dy, NULL, y, {dx, &df}};
  assert(!aigpu_unpool_host(&s, &a, 11));
  assert(y[0] == fill && y[1] == 7 && y[2] == fill);
  assert(dx[0] == -3 && !dx[1] && !dx[2] && !dx[3] && df == 11);
  s.collision = AIGPU_UNPOOL_LAST;
  assert(!aigpu_unpool_host(&s, &a, 1));
  assert(!dx[0] && !dx[1] && dx[2] == -3 && !dx[3]);
  s.collision = AIGPU_UNPOOL_MEAN;
  x[0] = FLT_MAX;
  x[2] = -FLT_MAX;
  assert(!aigpu_unpool_host(&s, &a, 1));
  assert(y[1] == -33 && dx[0] == -1 && dx[1] == -1 && dx[2] == -1);
  s.collision = AIGPU_UNPOOL_REJECT;
  assert(aigpu_unpool_host(&s, &a, 4) == AIGPU_FLASH_INVALID);
  s.collision = AIGPU_UNPOOL_SUM;
  x[2] = FLT_MAX;
  assert(aigpu_unpool_host(&s, &a, 4) == AIGPU_FLASH_NUMERIC);
  sites[3] = INT64_MIN;
  assert(aigpu_unpool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  sites[3] = 3;
  assert(aigpu_unpool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  sites[3] = 0;
  a.result = (float*)(void*)sites;
  assert(aigpu_unpool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  assert(y[1] == -33 && dx[0] == -1 && df == 11 && sites[0] == 1);
}

static void disabled(void) {
  aigpu_unpool_shape s = {{1, {3}, {1}, 1, 1}, 2, 3, AIGPU_UNPOOL_ENABLED, AIGPU_UNPOOL_REJECT};
  float x[] = {2, 4, 5}, fill = -9;
  int64_t sites[] = {0, 0, 0};
  uint8_t mask[] = {0, 0, 0};
  float dy = 12, y, dx[3], df;
  aigpu_unpool_arrays a = {{x, &fill}, sites, &dy, mask, &y, {dx, &df}};
  assert(!aigpu_unpool_host(&s, &a, 2));
  assert(y == fill && df == dy && !dx[0] && !dx[1] && !dx[2]);
  mask[1] = 1;
  assert(!aigpu_unpool_host(&s, &a, 2));
  assert(y == 4 && !df && !dx[0] && dx[1] == dy && !dx[2]);
  mask[2] = 3;
  assert(aigpu_unpool_host(&s, &a, 2) == AIGPU_FLASH_INVALID);
  mask[2] = 0;
  sites[2] = 1;
  assert(aigpu_unpool_host(&s, &a, 2) == AIGPU_FLASH_INVALID);
  a.indices = NULL;
  assert(aigpu_unpool_host(&s, &a, 2) == AIGPU_FLASH_NO_SPACE);
  assert(y == 4 && !df && dx[1] == dy);
}

int main(void) {
  transpose_of_max();
  duplicate();
  disabled();
  puts("C17 unpool, max-pool transpose, collisions, fill and rollback passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/pool/native.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>

static aigpu_pool_shape example(void) {
  aigpu_pool_shape s = {
    .window = {.rank = 1, .input = {3}, .kernel = {2}, .stride = {1}, .dilation = {1}},
    .batches = 1, .channels = 1, .gradients = 1,
  };
  return s;
}

static void extrema(void) {
  aigpu_pool_shape s = example();
  s.controls = AIGPU_POOL_RETURN_INDICES;
  float x[] = {-1, -1, -2}, dy[] = {2, 3};
  float y[2], dx[3];
  int64_t sites[2];
  aigpu_pool_arrays a = {{x}, dy, NULL, y, sites, {dx}};
  aigpu_pool_sizes n;
  assert(!aigpu_pool_requirements(&s, &n));
  assert(n.indices_bytes == 16 && n.staging_bytes == 36 && !n.index_bytes);
  assert(!aigpu_pool_host(&s, &a, 1));
  assert(y[0] == -1 && y[1] == -1 && sites[0] == 0 && sites[1] == 1);
  assert(dx[0] == 2 && dx[1] == 3 && dx[2] == 0);
  s.mode = AIGPU_POOL_MIN;
  assert(!aigpu_pool_host(&s, &a, 2));
  assert(y[0] == -1 && y[1] == -2 && sites[0] == 0 && sites[1] == 2);
  assert(dx[0] == 2 && dx[1] == 0 && dx[2] == 3);
  s.controls |= AIGPU_POOL_ENABLED;
  uint8_t enabled[] = {1, 0};
  a.enabled = enabled;
  assert(!aigpu_pool_host(&s, &a, 5));
  assert(sites[1] == -1 && !dx[2] && !y[1]);
  sites[0] = 100;
  y[0] = 33;
  dx[0] = 42;
  enabled[1] = 2;
  assert(aigpu_pool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  enabled[1] = 1;
  a.result = (float*)sites;
  assert(aigpu_pool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  a.result = y;
  a.indices = NULL;
  assert(aigpu_pool_host(&s, &a, 1) != 0);
  assert(y[0] == 33 && dx[0] == 42 && sites[0] == 100);
}

static void repeated(void) {
  aigpu_pool_shape s = example();
  s.window.input[0] = 1;
  s.window.kernel[0] = 4;
  s.window.before[0] = 2;
  s.window.after[0] = 1;
  s.window.boundary = AIGPU_SPATIAL_EDGE;
  s.controls = AIGPU_POOL_RETURN_INDICES;
  float x = -11, dy = 13, y, dx;
  int64_t site;
  aigpu_pool_arrays a = {{&x}, &dy, NULL, &y, &site, {&dx}};
  assert(!aigpu_pool_host(&s, &a, 3));
  assert(site == 0 && y == x && dx == dy);
  s.mode = AIGPU_POOL_SUM;
  s.controls = 0;
  a.indices = NULL;
  assert(!aigpu_pool_host(&s, &a, 3));
  assert(y == 4*x && dx == 4*dy);
  s.mode = AIGPU_POOL_LP;
  s.power = 128;
  x = 1e30f;
  assert(!aigpu_pool_host(&s, &a, 3));
  double ratio = pow(4., 1./128);
  assert(fabs(y/x - ratio) < 1e-6 && fabs(dx/dy - ratio) < 1e-6);
}

static void temperature(void) {
  aigpu_pool_shape s = example();
  s.window.input[0] = 2;
  s.optional = 2;
  s.gradients = 3;
  s.mode = AIGPU_POOL_LOGMEANEXP;
  float x[] = {1e10f, -1e10f}, dy = 1e20f, temp = 1e20f;
  float y, dx[2], dt;
  aigpu_pool_arrays a = {{x, &temp}, &dy, NULL, &y, NULL, {dx, &dt}};
  assert(!aigpu_pool_host(&s, &a, 3));
  assert(fabs(y - .5) < 1e-6 && fabs(dt + .5) < 1e-6);
  s.mode = AIGPU_POOL_SOFTMAX;
  assert(!aigpu_pool_host(&s, &a, 3));
  assert(fabs(y - 1) < 1e-6 && fabs(dt + 1) < 1e-6);
  x[0] = 0;
  x[1] = -40;
  temp = 1;
  assert(!aigpu_pool_host(&s, &a, 3));
  double ref = exp(-40) * dy;
  assert(fabs(dt / (1600 * ref) + 1) < 1e-6);
  assert(fabs(dx[1] / (39 * ref) + 1) < 1e-6);
  uint8_t mask = 0;
  s.controls = AIGPU_POOL_ENABLED;
  a.enabled = &mask;
  temp = 0;
  assert(aigpu_pool_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
}

int main(void) {
  extrema();
  repeated();
  temperature();
  puts("C17 pooling indices, first-tap ties, norm scaling and temperature tails passed");
  return 0;
}

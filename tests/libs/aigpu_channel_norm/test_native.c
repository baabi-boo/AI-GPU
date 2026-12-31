// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/channel_norm/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void training(void) {
  aigpu_channel_shape s = {0, {0}, 3, 1, 62, 15, AIGPU_CHANNEL_SAVE | AIGPU_CHANNEL_ENABLED,
                           AIGPU_CHANNEL_BATCH, 0, 0, 3, 3, .25f};
  aigpu_channel_sizes sizes = {0};
  assert(!aigpu_channel_requirements(&s, &sizes));
  assert(sizes.records == 1 && sizes.reduction_elements == 3);
  assert(sizes.saved_elements == 1 && sizes.updated_elements == 1);
  float x[] = {4, 27, 6}, gain = 2, bias = 3, residual[] = {5, 6, 7};
  float mean = 1, variance = 4, dy[] = {7, 14, 9};
  float dx[3], dg, db, dr[3], y[3], m, inv, next_m, next_v;
  uint8_t valid[] = {1, 0, 1};
  aigpu_channel_arrays a = {{x, &gain, &bias, residual, &mean, &variance},
                            dy, valid, y, &m, &inv, &next_m, &next_v, {dx, &dg, &db, dr}};
  assert(!aigpu_channel_host(&s, &a, 9));
  assert(m == 5 && inv == .5f && next_m == 2 && next_v == 3.5f);
  assert(y[0] == 7 && !y[1] && y[2] == 11);
  assert(dx[0] == -.75f && !dx[1] && dx[2] == .75f);
  assert(dg == 1 && db == 16 && dr[0] == 7 && !dr[1] && dr[2] == 9);

  valid[0] = 0;
  assert(aigpu_channel_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  valid[0] = 1;
  variance = -1;
  assert(aigpu_channel_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  variance = 0;
  dy[0] = dy[2] = FLT_MAX;
  assert(aigpu_channel_host(&s, &a, 2) == AIGPU_FLASH_NUMERIC);
  assert(next_m == 2 && next_v == 3.5f && dg == 1 && db == 16 && dx[2] == .75f);
  dy[0] = dy[2] = 1;
  a.saved_mean = x + 1;
  assert(aigpu_channel_host(&s, &a, 2) == AIGPU_FLASH_INVALID);
  assert(x[1] == 27);
}

static void frozen(void) {
  aigpu_channel_shape s = {1, {2}, 1, 1, 48, 49, AIGPU_CHANNEL_SAVE,
                           AIGPU_CHANNEL_FROZEN, 0, 0, 0, 1, 0};
  float x[] = {3, 7}, dy[] = {5, -9}, mean = 1, variance = 3;
  float dx[2], dm, dv, y[2], m, inv;
  aigpu_channel_arrays a = {{x, NULL, NULL, NULL, &mean, &variance},
                            dy, NULL, y, &m, &inv, NULL, NULL, {dx, NULL, NULL, NULL, &dm, &dv}};
  assert(!aigpu_channel_host(&s, &a, 3));
  assert(y[0] == 1 && y[1] == 3 && m == mean && inv == .5f);
  assert(dx[0] == 2.5f && dx[1] == -4.5f && dm == 2 && dv == 2.75f);
  variance = -1;
  assert(aigpu_channel_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  a.saved_mean = &inv;
  variance = 1;
  assert(aigpu_channel_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  assert(aigpu_channel_run(NULL, &s, &a) == AIGPU_FLASH_INVALID);
}

static void singleton(void) {
  aigpu_channel_shape s = {0, {0}, 1, 2, 0, 1, AIGPU_CHANNEL_SAVE,
                           AIGPU_CHANNEL_GROUP, 2, 0, 1, 1, 0};
  float x[] = {-4, 6}, dy[] = {1, 2}, dx[2], y[2], m[2], inv[2];
  aigpu_channel_arrays a = {{x}, dy, NULL, y, m, inv, NULL, NULL, {dx}};
  assert(!aigpu_channel_host(&s, &a, 3));
  assert(!y[0] && !y[1] && !dx[0] && !dx[1]);
  assert(inv[0] == 1 && inv[1] == 1 && m[0] == -4 && m[1] == 6);
  s.controls |= AIGPU_CHANNEL_RMS;
  assert(!aigpu_channel_host(&s, &a, 3));
  assert(!m[0] && !m[1]);
  assert(fabsf(dx[0] - powf(17, -1.5f)) < 1e-8f);
  assert(fabsf(dx[1] - 2 * powf(37, -1.5f)) < 1e-8f);
}

static void cancellation(void) {
  aigpu_channel_shape s = {1, {2}, 1, 1, 0, 1, 0,
                           AIGPU_CHANNEL_INSTANCE, 0, 0, 1, 0x1p-80f, 0};
  float x[] = {-1, 1}, dy[] = {-0x1p80f, 0x1p80f}, dx[2], y[2];
  aigpu_channel_arrays a = {{x}, dy, NULL, y, NULL, NULL, NULL, NULL, {dx}};
  for (s.partitions = 1; s.partitions <= 2; ++s.partitions) {
    assert(!aigpu_channel_host(&s, &a, 2));
    assert(dx[0] == -1 && dx[1] == 1);
  }
  x[0] = 0x1p80f;
  x[1] = x[0] + 0x1p57f;
  s.partitions = 2;
  assert(!aigpu_channel_host(&s, &a, 2));
  assert(y[0] == -1 && y[1] == 1);

  // Both covariance and variance lose low product bits if a pair
  // is projected through two large independent products.
  x[0] = 1.42006254f;
  x[1] = 2.538017e-14f;
  dy[0] = 7.993868e35f;
  dy[1] = -2.9260372e11f;
  float gain = 1.4893372f;
  s.optional = 2;
  s.epsilon = 0x1p-120f;
  a.inputs[AIGPU_CHANNEL_GAIN] = &gain;
  double d = .5 * ((double)x[0] - x[1]);
  double exact = .5 * ((double)dy[0] - dy[1]) * gain * s.epsilon / pow(d*d + s.epsilon, 1.5);
  for (s.partitions = 1; s.partitions <= 2; ++s.partitions) {
    assert(!aigpu_channel_host(&s, &a, 2));
    assert(fabs(dx[0] - exact) < 1e-6 && dx[1] == -dx[0]);
  }
}

int main(void) {
  training();
  frozen();
  singleton();
  cancellation();
  puts("C17 saved statistics, running updates, small epsilon, frozen state and mask checks passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/resample/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void identity(void) {
  float x[] = {2, 4, -1, -3}, dy[] = {.5, 2, 1, -1}, y[4], dx[4];
  aigpu_resample_shape s = {1, 1, 4, 44100, 44100, 4, AIGPU_RESAMPLE_HANN,
                            AIGPU_RESAMPLE_REFLECT, AIGPU_RESAMPLE_RAW, AIGPU_RESAMPLE_D_INPUT,
                            1, 0, 0, 0, {0, 0}};
  aigpu_resample_arrays a = {.input = x, .upstream = dy, .result = y, .d_input = dx};
  aigpu_resample_sizes sizes;
  assert(!aigpu_resample_requirements(&s, &sizes));
  assert(sizes.up == 1 && sizes.down == 1 && sizes.total_samples == 4 && sizes.taps == 8);
  assert(!aigpu_resample_host(&s, &a, 1));
  for (unsigned i = 0; i < 4; ++i) {
    assert(y[i] == x[i] && dx[i] == dy[i]);
  }
  s.flags = AIGPU_RESAMPLE_TABLE;
  s.count = 2;
  s.first = 1;
  a.d_input = NULL;
  a.upstream = NULL;
  assert(!aigpu_resample_host(&s, &a, 5));
  assert(y[0] == 4 && y[1] == -1);
  s.first = 3;
  assert(aigpu_resample_host(&s, &a, 1));
  assert(y[0] == 4);
}

static void dc(void) {
  float x[] = {0x1p100f, 0x1p100f, 0x1p100f}, y[5], dy[] = {1, 2, 3, 4, 5};
  float delay = -.25f, dshift, dbeta, drolloff;
  aigpu_resample_shape s = {1, 1, 3, 32000, 48000, 3, AIGPU_RESAMPLE_KAISER,
                            AIGPU_RESAMPLE_CIRCULAR, AIGPU_RESAMPLE_NORMALIZE,
                            AIGPU_RESAMPLE_DELAYS | AIGPU_RESAMPLE_TABLE
                            | AIGPU_RESAMPLE_D_DELAYS | AIGPU_RESAMPLE_D_ROLLOFF
                            | AIGPU_RESAMPLE_D_BETA, .9375f, 14, 0, 0, {0, 0}};
  aigpu_resample_arrays a = {x, &delay, dy, NULL, y, NULL, &dshift, &drolloff, &dbeta};
  assert(!aigpu_resample_host(&s, &a, 2));
  for (unsigned i = 0; i < 5; ++i) {
    assert(y[i] == x[0]);
  }
  assert(!dshift && !dbeta && !drolloff);
  s.padding = AIGPU_RESAMPLE_ZERO;
  s.normalization = AIGPU_RESAMPLE_VALID;
  assert(!aigpu_resample_host(&s, &a, 2));
  assert(!dshift && !dbeta && !drolloff && y[4] == x[0]);
  delay = 1;
  assert(aigpu_resample_host(&s, &a, 2));
  assert(!dshift && y[4] == x[0]);
}

static void sub_ulp(void) {
  float x[] = {0, 0x1p80f}, dy = 1, y, shift = 0x1p-80f, derivative;
  aigpu_resample_shape s = {1, 1, 2, 1, 1, 2, AIGPU_RESAMPLE_HANN, 0, 0,
                            AIGPU_RESAMPLE_DELAYS | AIGPU_RESAMPLE_D_DELAYS,
                            1, 0, 0, 1, {0, 0}};
  aigpu_resample_arrays a = {.input = x, .delays = &shift, .upstream = &dy, .result = &y,
                             .d_delays = &derivative};
  assert(!aigpu_resample_host(&s, &a, 1));
  assert(y == .5f && derivative == 0x1p79f);
  shift = -shift;
  s.flags |= AIGPU_RESAMPLE_TABLE;
  assert(!aigpu_resample_host(&s, &a, 1));
  assert(y == -.5f && derivative == 0x1p79f);
}

static void failures(void) {
  float x = 1, y[2] = {7, 7}, delay = .5f;
  uint32_t length = 1;
  aigpu_resample_shape s = {1, 1, 1, 1, 2, 1, 0, 0, AIGPU_RESAMPLE_VALID,
                            AIGPU_RESAMPLE_DELAYS | AIGPU_RESAMPLE_LENGTHS, 1, 0, 0, 0, {0, 0}};
  aigpu_resample_arrays a = {.input = &x, .delays = &delay, .lengths = &length, .result = y};
  assert(aigpu_resample_host(&s, &a, 1));
  assert(y[0] == 7 && y[1] == 7);
  length = 2;
  assert(aigpu_resample_host(&s, &a, 1));
  length = 0;
  assert(!aigpu_resample_host(&s, &a, 1));
  assert(!y[0] && !y[1]);
  x = NAN;
  assert(aigpu_resample_host(&s, &a, 1));
  x = 0;
  assert(aigpu_resample_run(NULL, &s, &a));
  assert(aigpu_resample_host(&s, &a, 0));
  a.input = y;
  assert(aigpu_resample_host(&s, &a, 1));
}

int main(void) {
  identity();
  dc();
  sub_ulp();
  failures();
  puts("C17 rational resampling, exact DC, tiny phase and rollback passed");
  return 0;
}

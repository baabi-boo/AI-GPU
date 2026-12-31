// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/mel/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void clipped(void) {
  float signal[] = {2, 2, 0}, coefficient = 1, dy[] = {2, 1, 4}, output[3], dx[3], df;
  aigpu_mel_shape s = {1, 3, 1, 1, 0, 0, 0, AIGPU_MEL_CUSTOM, AIGPU_MEL_LOG,
                       AIGPU_MEL_D_INPUT | AIGPU_MEL_D_FILTER,
                       0, 0, 0, 1, .25f, 1, 1, 0, 0, 0};
  aigpu_mel_arrays a = {signal, &coefficient, dy, NULL, output, dx, &df, NULL};
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(output[0] == (float)log(2.) && output[1] == output[0]);
  assert(output[2] == (float)(log(2.)-1));
  assert(dx[0] == 2 && dx[1] == 1.5f && !dx[2] && df == 7);
  signal[2] = .25f;
  s.top = 0;
  assert(!aigpu_mel_host(&s, &a, 3));
  assert(dx[0] == 1 && dx[1] == .5f && !dx[2] && df == 3);
  s.compression = AIGPU_MEL_IDENTITY;
  s.minimum = 0;
  coefficient = 0;
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(!output[0] && !dx[1] && df == 7);
  s.flags |= AIGPU_MEL_REQUIRE_NONEMPTY;
  assert(aigpu_mel_host(&s, &a, 1));
  assert(df == 7);
}

static void derivatives(void) {
  float signal[] = {1, 3, 7}, output[9], dx[3], coefficient = 1;
  float upstream[] = {0, 0, 0, 0, 0, 1, 0, 0, 0};
  aigpu_mel_shape s = {1, 3, 1, 1, 0, 2, 1, AIGPU_MEL_CUSTOM, AIGPU_MEL_IDENTITY,
                       AIGPU_MEL_D_INPUT, 0, 0, 0, 1, 0, 0, 1, 0x1p80f, 0, 0};
  aigpu_mel_arrays a = {signal, &coefficient, upstream, NULL, output, dx, NULL, NULL};
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(output[0] == s.bias && output[1] == 1 && output[2] == 1);
  assert(output[4] == 3 && output[5] == .5f && output[7] == 2 && output[8] == -.5f);
  assert(dx[0] == .25f && dx[1] == -.5f && dx[2] == .25f);
}

static void narrow_range(void) {
  float signal[] = {2, 1}, coefficient = 1, output[4];
  aigpu_mel_shape s = {1, 2, 1, 1, 0, 1, 1, AIGPU_MEL_CUSTOM, AIGPU_MEL_LOG,
                       0, 0, 0, 0, 1, .25f, 0x1p-80f, 0x1p80f, 0, 0, 0};
  aigpu_mel_arrays a = {.input = signal, .filter = &coefficient, .result = output};
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(output[1] == -.5f && output[3] == -.5f);
  float weights[] = {1, .5f};
  s.cepstra = s.bands = 2;
  s.frames = 1;
  s.order = s.radius = 0;
  a.filter = weights;
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(output[1] == (float)sqrt(2.));
}

static void generated(void) {
  float signal[] = {0, 1, 2, 3, 4}, bank[15], output[3];
  aigpu_mel_shape s = {1, 1, 8, 3, 0, 0, 0, AIGPU_MEL_LINEAR_HZ, AIGPU_MEL_IDENTITY,
                       AIGPU_MEL_RETURN_BANK | AIGPU_MEL_REQUIRE_NONEMPTY,
                       8000, 0, 4000, 2, 0, 0, 1, 0, 0, 0};
  aigpu_mel_arrays a = {.input = signal, .result = output, .bank = bank};
  aigpu_mel_sizes sizes;
  assert(!aigpu_mel_requirements(&s, &sizes));
  assert(sizes.bins == 5 && sizes.bank_elements == 15 && !sizes.adjoint_bytes);
  assert(!aigpu_mel_host(&s, &a, 7));
  for (size_t i = 0; i < 3; ++i) {
    assert(output[i] == signal[i+1]*signal[i+1]);
    for (size_t k = 0; k < 5; ++k) {
      assert(bank[5*i+k] == (k == i+1));
    }
  }
  s.flags |= AIGPU_MEL_AREA;
  assert(!aigpu_mel_host(&s, &a, 1));
  assert(output[1] == .004f && bank[1] == .001f);
  s.high = 1000;
  assert(aigpu_mel_host(&s, &a, 1));
  assert(output[1] == .004f && bank[1] == .001f);
  s.high = 4000;
  signal[1] = -2;
  assert(aigpu_mel_host(&s, &a, 1));
  signal[1] = FLT_MAX;
  assert(aigpu_mel_host(&s, &a, 1));
  signal[1] = NAN;
  assert(aigpu_mel_host(&s, &a, 1));
  signal[1] = 2;
  assert(aigpu_mel_host(&s, &a, 0));
  assert(aigpu_mel_run(NULL, &s, &a));
  a.result = signal;
  assert(aigpu_mel_host(&s, &a, 1));
}

int main(void) {
  clipped();
  derivatives();
  narrow_range();
  generated();
  puts("C17 Mel bank, tied clipping, second differences, learned zeros and rollback passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/stft/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void single_frame(void) {
  float x[] = {1, 2, 3, 4}, win[] = {1, 1, 1, 1}, dy[] = {1, 5, 0, 1, 0, -1};
  float y[6], dx[4], dw[4], envelope[4];
  aigpu_stft_shape s = {1, 4, 4, 4, 4, AIGPU_STFT_CUSTOM, AIGPU_STFT_ZERO,
                        AIGPU_STFT_ONE_SIDED | AIGPU_STFT_D_INPUT | AIGPU_STFT_D_WINDOW
                        | AIGPU_STFT_ENVELOPE, 0, 0, {0, 0}};
  aigpu_stft_arrays a = {x, win, dy, NULL, y, dx, dw, envelope};
  aigpu_stft_sizes sizes;
  assert(!aigpu_stft_requirements(&s, &sizes));
  assert(sizes.frames == 1 && sizes.bins == 3 && sizes.transform_size == 4);
  assert(!aigpu_stft_host(&s, &a, 3));
  assert(y[0] == 10 && !y[1] && y[2] == -2 && y[3] == 2 && y[4] == -2 && !y[5]);
  assert(dx[0] == 1 && !dx[1] && dx[2] == 1 && dx[3] == 2);
  for (size_t i = 0; i < 4; ++i) {
    assert(dw[i] == x[i]*dx[i] && envelope[i] == 1);
  }
  y[1] = y[5] = FLT_MAX;
  s.flags |= AIGPU_STFT_INVERSE;
  float restored[4], gradient[6];
  a.input = y;
  a.output = restored;
  a.upstream = x;
  a.d_input = gradient;
  assert(!aigpu_stft_host(&s, &a, 3));
  for (size_t i = 0; i < 4; ++i) {
    assert(restored[i] == x[i] && dw[i] == -x[i]*x[i]);
  }
  assert(gradient[0] == 2.5f && !gradient[1] && gradient[2] == -1);
  assert(gradient[3] == 1 && gradient[4] == -.5f && !gradient[5]);
  win[2] = 0;
  assert(aigpu_stft_host(&s, &a, 1));
  assert(restored[2] == 3 && envelope[2] == 1 && dw[2] == -9);
  s.flags |= AIGPU_STFT_ALLOW_GAPS;
  assert(!aigpu_stft_host(&s, &a, 1));
  assert(!restored[2] && !envelope[2] && !dw[2]);
  s.minimum = 1;
  assert(!aigpu_stft_host(&s, &a, 1));
  assert(!restored[1] && !dw[3] && !gradient[0]);
}

static void filtered(void) {
  float x[] = {2, 5, 4, 1, 1, 1}, output[12], dx[6], signal[6], ds[12];
  float upstream[] = {1, 8, 1, 6, 1, 4, 1, 2, 1, 0, 1, 0};
  uint32_t lengths[] = {3, 1};
  aigpu_stft_shape s = {2, 3, 1, 1, 1, AIGPU_STFT_HANN, AIGPU_STFT_ZERO,
                        AIGPU_STFT_D_INPUT | AIGPU_STFT_LENGTHS, .5f, 0, {0, 0}};
  aigpu_stft_arrays a = {x, NULL, upstream, lengths, output, dx, NULL, NULL};
  assert(!aigpu_stft_host(&s, &a, 2));
  assert(output[0] == 2 && output[2] == 4 && output[4] == 1.5f && output[6] == 1);
  assert(!output[8] && !output[10] && dx[0] == .5f && dx[2] == 1 && !dx[5]);
  s.flags |= AIGPU_STFT_INVERSE;
  a.input = output;
  a.output = signal;
  a.upstream = x;
  a.d_input = ds;
  assert(!aigpu_stft_host(&s, &a, 2));
  assert(ds[0] == 5.5f && ds[2] == 7 && ds[4] == 4 && ds[6] == 1);
  assert(!ds[8] && !ds[10]);
  for (size_t i = 0; i < 6; ++i) {
    assert(signal[i] == (i < 4 ? x[i] : 0));
  }
  lengths[1] = 4;
  assert(aigpu_stft_host(&s, &a, 1));
  assert(signal[2] == 4 && ds[0] == 5.5f);
}

static void controls(void) {
  aigpu_stft_shape s = {1, 2, 2, 1, 2, 0, 0, 0, 0, 0, {0, 0}};
  float x[] = {FLT_MAX, FLT_MAX}, y[] = {1, 2, 3, 4};
  aigpu_stft_arrays a = {.input = x, .output = y};
  assert(aigpu_stft_host(&s, &a, 1));
  assert(y[0] == 1 && y[3] == 4);
  x[1] = NAN;
  assert(aigpu_stft_host(&s, &a, 1));
  x[0] = x[1] = 0;
  assert(aigpu_stft_run(NULL, &s, &a));
  assert(aigpu_stft_host(&s, &a, 0));
  a.output = x;
  assert(aigpu_stft_host(&s, &a, 1));
  a.output = y;
  a.d_window = x;
  assert(aigpu_stft_host(&s, &a, 1));
  a.d_window = NULL;
  assert(!aigpu_stft_host(&s, &a, 1));
  assert(!y[0] && !y[3]);
}

int main(void) {
  single_frame();
  filtered();
  controls();
  puts("C17 STFT and ISTFT, overlap admission, filter adjoints and rollback passed");
  return 0;
}

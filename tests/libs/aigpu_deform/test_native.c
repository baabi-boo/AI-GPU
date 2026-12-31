// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/deform/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static aigpu_deform_shape line(uint32_t length, uint32_t taps) {
  aigpu_deform_shape s = {0};
  s.window.rank = 1;
  s.window.input[0] = length;
  s.window.kernel[0] = taps;
  s.window.stride[0] = s.window.dilation[0] = 1;
  s.batches = s.input = s.output = s.groups = s.offset_groups = 1;
  s.offset_scale = 1;
  return s;
}

static void neighbors(void) {
  aigpu_deform_shape s = line(3, 1);
  s.gradients = 7;
  float x[] = {0x1p70f, 0, 0x1p70f};
  float shifts[] = {0, 0x1p-70f, 0}, w = 1, seed[] = {0, 1, 0};
  float dx[3], dw, dg[3], result[3];
  aigpu_deform_arrays a = {{x, &w, shifts}, seed, NULL, result, {dx, &dw, dg}};
  for (uint32_t strategy = 0; strategy < 4; ++strategy) {
    s.controls = strategy << 3;
    assert(!aigpu_deform_host(&s, &a, 8));
    assert(result[1] == 1 && dw == 1 && dg[1] == 0x1p70f);
    assert(!dx[0] && dx[1] == 1 && dx[2] == 0x1p-70f);
    shifts[1] = -0x1p-70f;
    assert(!aigpu_deform_host(&s, &a, 8));
    assert(result[1] == 1 && dw == 1 && dg[1] == -0x1p70f);
    assert(dx[0] == 0x1p-70f && dx[1] == 1 && !dx[2]);
    shifts[1] = 0x1p-70f;
  }
}

static void tails(void) {
  aigpu_deform_shape s = line(2, 2);
  s.controls = AIGPU_DEFORM_INDEX | AIGPU_DEFORM_LOWER;
  s.optional = 8;
  s.gradients = 8;
  s.modulation = AIGPU_DEFORM_SOFTMAX;
  float x[] = {1e20f, 0}, w[] = {1, 1}, offset[] = {0, 0}, logits[] = {0, -40};
  float dm[2], result, dy = 1;
  aigpu_deform_arrays a = {{x, w, offset, logits}, &dy, NULL, &result, {NULL, NULL, NULL, dm}};
  assert(!aigpu_deform_host(&s, &a, 1));
  assert(result == x[0]);
  assert(fabs(dm[0] - 424.8354) < .001 && dm[0] == -dm[1]);

  s.modulation = AIGPU_DEFORM_SIGMOID;
  logits[0] = 40;
  assert(!aigpu_deform_host(&s, &a, 7));
  assert(fabs(dm[0] - 424.8354) < .001 && dm[1] == 0);

  s.modulation = AIGPU_DEFORM_SOFTMAX;
  logits[0] = logits[1] = -FLT_MAX;
  assert(!aigpu_deform_host(&s, &a, 3));
  assert(result == .5f*x[0]);
  assert(dm[0] == .25f*x[0] && dm[1] == -dm[0]);
}

static void knots(void) {
  aigpu_deform_shape s = line(2, 1);
  s.gradients = 4;
  float x[] = {5, 9}, scale = 1, offset[] = {0, 0}, seed[] = {1, -1};
  float y[2], dg[2];
  aigpu_deform_arrays a = {{x, &scale, offset}, seed, NULL, y, {NULL, NULL, dg}};
  for (uint32_t i = 0; i < 4; ++i) {
    s.window.boundary = i;
    assert(!aigpu_deform_host(&s, &a, 2));
    assert(y[0] == 5 && y[1] == 9 && dg[0] == 4);
    assert(dg[1] == (i == AIGPU_SPATIAL_ZERO ? 9 : (i == AIGPU_SPATIAL_EDGE ? 0 : 4)));
  }

  offset[0] = FLT_MAX;
  offset[1] = -FLT_MAX;
  assert(!aigpu_deform_host(&s, &a, 2));
  assert(y[0] == 5 && y[1] == 9 && dg[0] == 4 && dg[1] == 4);
  s.window.boundary = AIGPU_SPATIAL_ZERO;
  assert(!aigpu_deform_host(&s, &a, 2));
  assert(!y[0] && !y[1] && !dg[0] && !dg[1]);
}

static void reject(void) {
  aigpu_deform_shape s = line(2, 1);
  s.gradients = 4;
  float x[] = {1, 2}, w = 1, offset[] = {0, 0}, seed[] = {1, FLT_MAX};
  float y[] = {6, 7}, dg[] = {8, 9};
  aigpu_deform_arrays a = {{x, &w, offset}, seed, NULL, y, {NULL, NULL, dg}};
  assert(aigpu_deform_host(&s, &a, 6));
  assert(y[0] == 6 && y[1] == 7 && dg[0] == 8 && dg[1] == 9);
  seed[1] = 1;
  a.derivatives[2] = y + 1;
  assert(aigpu_deform_host(&s, &a, 6));
  assert(y[0] == 6 && y[1] == 7);
  a.derivatives[2] = dg;
  offset[0] = NAN;
  assert(aigpu_deform_host(&s, &a, 6));
  assert(y[0] == 6 && y[1] == 7 && dg[0] == 8 && dg[1] == 9);
}

int main(void) {
  neighbors();
  tails();
  knots();
  reject();
  puts("C17 signed offsets, knots, extreme logits and late derivative rollback passed");
  return 0;
}

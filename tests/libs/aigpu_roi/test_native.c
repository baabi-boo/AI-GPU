// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/roi/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void linear(void) {
  aigpu_roi_shape s = {1, {4}, {2}, {2}, 1, 1, 1, 1, 12, 15, AIGPU_ROI_ALIGNED,
                       AIGPU_ROI_ALIGN_AVERAGE, AIGPU_ROI_CLIP, 2, {1}, .25f};
  float x[] = {1, 3, 5, 7}, box[] = {0, 0, 4};
  float offsets[] = {0, 0}, weights[] = {1, 1}, seed[] = {2, -1};
  float y[2], dx[4], db[3], dg[2], dw[2];
  aigpu_roi_arrays a = {{x, box, offsets, weights}, seed, NULL, y, {dx, db, dg, dw}};
  assert(!aigpu_roi_host(&s, &a, 5));
  assert(y[0] == 2 && y[1] == 6);
  assert(dx[0] == 1 && dx[1] == 1 && dx[2] == -.5f && dx[3] == -.5f);
  assert(!db[0] && db[1] == 2.625f && db[2] == .375f);
  assert(dg[0] == 4 && dg[1] == -1 && dw[0] == 4 && dw[1] == -6);
  s.controls |= AIGPU_ROI_TABLE;
  s.samples[0] = 0;
  s.sample_limit = 1;
  assert(aigpu_roi_host(&s, &a, 2));
  assert(y[0] == 2 && db[2] == .375f);
  s.sample_limit = 2;
  box[0] = .5f;
  assert(aigpu_roi_host(&s, &a, 2));
  box[0] = 0;
  box[2] = -1;
  assert(aigpu_roi_host(&s, &a, 2));
  box[2] = 4;
  assert(!aigpu_roi_host(&s, &a, 2));
  assert(y[0] == 2 && y[1] == 6 && dg[0] == 4 && dg[1] == -1);
}

static void rational_knots(void) {
  aigpu_roi_shape s = {1, {4}, {1}, {3}, 1, 1, 1, 1, 0, 2, AIGPU_ROI_ALIGNED,
                       AIGPU_ROI_ALIGN_AVERAGE, AIGPU_ROI_CLIP, 3, {1}, 0};
  float x[] = {0, 0, 0, 1}, box[] = {0, 0, 3};
  float dy = 3, y, db[3];
  aigpu_roi_arrays a = {{x, box}, &dy, NULL, &y, {NULL, db}};
  for (unsigned i = 0; i < 4; ++i) {
    s.controls = AIGPU_ROI_ALIGNED | ((i & 1) ? AIGPU_ROI_TABLE : 0);
    s.samples[0] = (i & 2) ? 0 : 3;
    assert(!aigpu_roi_host(&s, &a, 2));
    assert(y == 0 && db[0] == 0 && db[1] == 1.f/6 && db[2] == 5.f/6);
  }
}

static void tiny(void) {
  aigpu_roi_shape s = {1, {3}, {1}, {1}, 1, 1, 1, 1, 4, 4, AIGPU_ROI_ALIGNED,
                       AIGPU_ROI_ALIGN_AVERAGE, AIGPU_SPATIAL_ZERO, 1, {1}, .5f};
  float x[] = {0x1p70f, 0, 0x1p70f}, box[] = {0, .5f, 2.5f};
  float offset = 0x1p-70f, dy = 1, y, dg;
  aigpu_roi_arrays a = {{x, box, &offset}, &dy, NULL, &y, {NULL, NULL, &dg}};
  assert(!aigpu_roi_host(&s, &a, 1));
  assert(y == 1 && dg == 0x1p70f);
  s.controls |= AIGPU_ROI_TABLE;
  offset = -offset;
  assert(!aigpu_roi_host(&s, &a, 1));
  assert(y == 1 && dg == -0x1p70f);
}

static void rotate(void) {
  aigpu_roi_shape s = {2, {2, 2}, {2, 2}, {1, 1}, 1, 1, 1, 1, 0, 3,
                       AIGPU_ROI_ALIGNED | AIGPU_ROI_ROTATED | AIGPU_ROI_DEGREES,
                       AIGPU_ROI_ALIGN_AVERAGE, AIGPU_ROI_CLIP, 1, {1, 1}, 0};
  float x[] = {1, 2, 3, 4}, box[] = {0, 1, 1, 2, 2, 90};
  float seed[] = {1, 2, 4, 8}, y[4], dx[4], db[6];
  aigpu_roi_arrays a = {{x, box}, seed, NULL, y, {dx, db}};
  assert(!aigpu_roi_host(&s, &a, 1));
  assert(y[0] == 3 && y[1] == 1 && y[2] == 4 && y[3] == 2);
  assert(dx[0] == 2 && dx[1] == 8 && dx[2] == 1 && dx[3] == 4);
  assert(db[0] == 0 && db[1] == 3 && db[2] == 20);
  s.controls |= AIGPU_ROI_CLOCKWISE;
  assert(!aigpu_roi_host(&s, &a, 1));
  assert(y[0] == 2 && y[1] == 4 && y[2] == 1 && y[3] == 3);
}

static void ties(void) {
  aigpu_roi_shape s = {2, {2, 2}, {1, 1}, {3, 3}, 1, 1, 1, 1, 0, 1,
                       AIGPU_ROI_ALIGNED | AIGPU_ROI_TABLE,
                       AIGPU_ROI_ALIGN_MAX, AIGPU_ROI_CLIP, 9, {1, 1}, 0};
  float x[] = {1, 1, 1, 1}, box[] = {0, .5f, .5f, 1.5f, 1.5f};
  float dy = 36, y, dx[4];
  aigpu_roi_arrays a = {{x, box}, &dy, NULL, &y, {dx}};
  assert(!aigpu_roi_host(&s, &a, 1));
  assert(y == 1 && dx[0] == 25 && dx[1] == 5 && dx[2] == 5 && dx[3] == 1);
}

static void clipped(void) {
  aigpu_roi_shape s = {1, {3}, {2}, {0}, 1, 1, 1, 1, 0, 1, 0,
                       AIGPU_ROI_POOL_MAX, AIGPU_ROI_CLIP, 0, {1}, 0};
  float x[] = {-4, -4, -7}, box[] = {0, -3.5f, 1.5f};
  float dy[] = {2, 3}, result[2], dx[3];
  aigpu_roi_arrays a = {{x, box}, dy, NULL, result, {dx}};
  assert(!aigpu_roi_host(&s, &a, 2));
  assert(!result[0] && result[1] == -4 && dx[0] == 3 && !dx[1] && !dx[2]);
  s.mode = AIGPU_ROI_POOL_AVERAGE;
  assert(!aigpu_roi_host(&s, &a, 2));
  assert(!result[0] && result[1] == -5 && dx[0] == 1 && dx[1] == 1 && dx[2] == 1);
  box[2] = FLT_MAX;
  assert(aigpu_roi_host(&s, &a, 2));
  assert(!result[0] && result[1] == -5);
  box[2] = -10;
  a.derivatives[0] = result;
  assert(aigpu_roi_host(&s, &a, 2));
}

int main(void) {
  linear();
  rational_knots();
  tiny();
  rotate();
  ties();
  clipped();
  puts("C17 ROI sampling, parameter gradients, quarter turns, ties and clipped bins passed");
  return 0;
}

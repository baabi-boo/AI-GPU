// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/patch/native.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>

static aigpu_patch_shape example(void) {
  aigpu_spatial_window w = {
    .rank = 1, .input = {3}, .kernel = {2}, .stride = {1}, .dilation = {1},
  };
  return (aigpu_patch_shape){w, 1, 1, 2, 3, 0, AIGPU_PATCH_SUM, 0};
}

static void weighted(void) {
  aigpu_patch_shape s = example();
  aigpu_patch_sizes n;
  float x[] = {1, 2, 3}, w[] = {1, -2}, dy[] = {1, 2, 3, 4};
  float y[4], dx[3], dw[2];
  aigpu_patch_arrays a = {{x, w}, dy, NULL, y, {dx, dw}};
  assert(!aigpu_patch_requirements(&s, &n));
  assert(!n.indexed && !n.index_bytes && !n.workspace_bytes);
  assert(n.elements[0] == 3 && n.elements[1] == 2 && n.result_elements == 4);
  assert(!aigpu_patch_host(&s, &a, 4));
  assert(y[0] == 1 && y[1] == 2 && y[2] == -4 && y[3] == -6);
  assert(dx[0] == 1 && dx[1] == -4 && dx[2] == -8);
  assert(dw[0] == 5 && dw[1] == 18);
  s.controls = AIGPU_PATCH_FOLD | AIGPU_PATCH_INDEX;
  s.normalization = AIGPU_PATCH_ENERGY;
  assert(!aigpu_patch_requirements(&s, &n));
  assert(n.indexed && n.index_bytes == 96 && n.workspace_bytes == 192);
  assert(n.elements[0] == 4 && n.result_elements == 3);
  float image[3], dimage[] = {1, 1, 1}, dh[4];
  aigpu_patch_arrays b = {{y, w}, dimage, NULL, image, {dh, dw}};
  assert(!aigpu_patch_host(&s, &b, 7));
  assert(image[0] == 1 && image[1] == 2 && image[2] == 3);
  assert(dh[0] == 1 && dh[1] == .2f && dh[2] == -.4f && dh[3] == -.5f);
  assert(fabs(dw[0] + 1.4) < 1e-6 && fabs(dw[1] - 2.3) < 1e-6);
  w[0] = w[1] = 0;
  assert(!aigpu_patch_host(&s, &b, 1));
  assert(!image[0] && !image[1] && !image[2] && !dw[0] && !dw[1]);
  assert(!dh[0] && !dh[1] && !dh[2] && !dh[3]);
  s.epsilon = .25f;
  assert(!aigpu_patch_host(&s, &b, 1));
  assert(dw[0] == 12 && dw[1] == -40 && !image[2]);
}

static void complement(void) {
  aigpu_patch_shape s = example();
  s.controls = AIGPU_PATCH_FOLD;
  s.normalization = AIGPU_PATCH_ENERGY;
  s.gradients = 2;
  s.epsilon = 1e-20f;
  float w[] = {1, 1};
  float dy[] = {0, 1, 0};
  float x[] = {0, 1e20f, 0, 0};
  float y[3], dw[2];
  aigpu_patch_arrays a = {{x, w}, dy, NULL, y, {NULL, dw}};
  assert(!aigpu_patch_host(&s, &a, 3));
  assert(y[1] == x[1] / 2);
  assert(fabs(dw[0] - .25) < 1e-6 && dw[1] == -y[1]);
  s.controls |= AIGPU_PATCH_ENABLED;
  uint8_t mask[] = {1, 7};
  a.enabled = mask;
  y[0] = 47;
  dw[0] = 23;
  assert(aigpu_patch_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  mask[1] = 0;
  a.derivatives[AIGPU_PATCH_WEIGHT] = y;
  assert(aigpu_patch_host(&s, &a, 1) == AIGPU_FLASH_INVALID);
  a.derivatives[AIGPU_PATCH_WEIGHT] = dw;
  w[0] = NAN;
  assert(aigpu_patch_host(&s, &a, 2) == AIGPU_FLASH_NUMERIC);
  assert(y[0] == 47 && dw[0] == 23);
}

int main(void) {
  weighted();
  complement();
  puts("C17 patches, weighted reconstruction, energy tails and rollback passed");
  return 0;
}

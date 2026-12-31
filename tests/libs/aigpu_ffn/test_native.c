// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/ffn/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#define BIT(i) (1u << (i))

static void gated(void) {
  const float x[] = {2, 7};
  const float gate = 3, up = 4, down = 5, bg = 1, bu = -1, bd = 2;
  const float gain = 2, shift = 1, residual[] = {7, 8}, scale = 2;
  const float dy[] = {3, 11};
  uint8_t keep[] = {1, 1}, enabled[] = {1, 0};
  float y[2] = {0}, gradients[AIGPU_FFN_COUNT][2] = {{0}};
  aigpu_ffn_shape shape = {
    .rows = 2, .input = 1, .hidden = 1, .output = 1,
    .optional = 2047 ^ (BIT(AIGPU_FFN_X) | BIT(AIGPU_FFN_GATE) | BIT(AIGPU_FFN_DOWN)),
    .gradients = 2047, .activation = AIGPU_FFN_IDENTITY,
    .controls = AIGPU_FFN_ENABLED | AIGPU_FFN_HIDDEN_KEEP | AIGPU_FFN_OUTPUT_KEEP,
    .alpha = .5f, .beta = -2, .up_shift = 1, .hidden_multiplier = 2, .output_multiplier = 2
  };
  aigpu_ffn_arrays arrays = {
    .inputs = {x, &gate, &up, &down, &bg, &bu, &bd, &gain, &shift, residual, &scale},
    .upstream = dy, .hidden_keep = keep, .output_keep = keep, .enabled = enabled, .result = y
  };
  aigpu_ffn_sizes sizes;
  assert(!aigpu_ffn_requirements(&shape, &sizes));
  assert(sizes.workspace_bytes == 6 * 2 * 8);
  assert(sizes.staging_bytes == (2 + 13) * 4);
  assert(sizes.device_bytes == sizes.staging_bytes + sizes.workspace_bytes + (13 + 2) * 4 + 6);
  const float expected[] = {14880, 6000, 4800, 3840, 1200, 960, 6, 14880, 7440, -6, 9606};
  for (unsigned i = 0; i < AIGPU_FFN_COUNT; ++i) {
    arrays.derivatives[i] = gradients[i];
    assert(sizes.elements[i] == (i == AIGPU_FFN_X || i == AIGPU_FFN_RESIDUAL ? 2 : 1));
  }
  for (unsigned i = 0; i < 2; ++i) {
    if (i) {
      shape.controls |= AIGPU_FFN_CHECKPOINT;
      aigpu_ffn_sizes small;
      assert(!aigpu_ffn_requirements(&shape, &small));
      assert(small.workspace_bytes + 16 == sizes.workspace_bytes);
      assert(small.device_bytes + 16 == sizes.device_bytes);
    }
    assert(!aigpu_ffn_host(&shape, &arrays, i ? 1 : UINT32_MAX));
    assert(y[0] == 6390 && y[1] == 0);
    for (unsigned j = 0; j < AIGPU_FFN_COUNT; ++j) {
      assert(gradients[j][0] == expected[j]);
      assert(gradients[j][1] == 0);
    }
  }
  keep[0] = 0;
  assert(!aigpu_ffn_host(&shape, &arrays, 3));
  assert(y[0] == -14 && y[1] == 0);
  for (unsigned j = 0; j < AIGPU_FFN_COUNT; ++j) {
    assert(gradients[j][0] == (j == AIGPU_FFN_RESIDUAL ? -6 : 0));
  }
  keep[0] = 2;
  y[0] = 77;
  gradients[10][0] = 99;
  assert(aigpu_ffn_host(&shape, &arrays, 3) != 0);
  keep[0] = 1;
  arrays.derivatives[0] = y;
  assert(aigpu_ffn_host(&shape, &arrays, 3) == AIGPU_FLASH_INVALID);
  arrays.derivatives[0] = gradients[0];
  arrays.hidden_keep = NULL;
  assert(aigpu_ffn_host(&shape, &arrays, 3) != 0);
  arrays.hidden_keep = keep;
  shape.alpha = FLT_MAX;
  assert(aigpu_ffn_host(&shape, &arrays, 3) == AIGPU_FLASH_NUMERIC);
  assert(y[0] == 77 && gradients[10][0] == 99);
  assert(aigpu_ffn_host(&shape, &arrays, 0) != 0);
  assert(aigpu_ffn_run(NULL, &shape, &arrays) != 0);
  assert(aigpu_ffn_host(NULL, &arrays, 3) != 0 && aigpu_ffn_host(&shape, NULL, 3) != 0);
  assert(aigpu_ffn_requirements(NULL, &sizes) != 0 && aigpu_ffn_requirements(&shape, NULL) != 0);
  shape.epsilon = 1;
  aigpu_ffn_sizes saved = sizes;
  assert(aigpu_ffn_requirements(&shape, &sizes) != 0);
  assert(!memcmp(&saved, &sizes, sizeof(saved)));
}

static void sigmoid_tail(void) {
  float x = 120, gate = 1, down = 1, dy = 0x1p100f;
  float y, dx;
  aigpu_ffn_shape s = {
    .rows = 1, .input = 1, .hidden = 1, .output = 1, .activation = AIGPU_FFN_SIGMOID,
    .gradients = BIT(AIGPU_FFN_X), .alpha = 1
  };
  aigpu_ffn_arrays a = {
    .inputs = {&x, &gate, NULL, &down}, .upstream = &dy, .result = &y, .derivatives = {&dx}
  };
  assert(!aigpu_ffn_host(&s, &a, 5));
  assert(y == 1 && dx == (float)(dy * exp(-120)));
  x = -120;
  assert(!aigpu_ffn_host(&s, &a, 5));
  assert(y == 0 && dx == (float)(dy * exp(-120)));
}

static void residual(void) {
  float x = 1, gate = 1, down = 0x1p100f, bias = 17, skip = -0x1p100f;
  float y = 0;
  aigpu_ffn_shape s = {
    .rows = 1, .input = 1, .hidden = 1, .output = 1, .alpha = 1, .beta = 1,
    .optional = BIT(AIGPU_FFN_DOWN_BIAS) | BIT(AIGPU_FFN_RESIDUAL)
  };
  aigpu_ffn_arrays a = {.inputs = {&x, &gate, NULL, &down}, .result = &y};
  a.inputs[AIGPU_FFN_DOWN_BIAS] = &bias;
  a.inputs[AIGPU_FFN_RESIDUAL] = &skip;
  assert(!aigpu_ffn_host(&s, &a, 5));
  assert(y == 17);
}

int main(void) {
  gated();
  sigmoid_tail();
  residual();
  puts("C17 feed-forward projection, dropout, gradients and checkpoint replay passed");
  return 0;
}

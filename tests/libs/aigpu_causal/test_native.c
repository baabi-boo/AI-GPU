// SPDX-License-Identifier: Apache-2.0
#include <aigpu_dnn/causal/native.h>

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#define BIT(index) (1u << (index))

_Static_assert(sizeof(aigpu_causal_shape) == 56, "shape ABI");
_Static_assert(sizeof(aigpu_causal_sizes) == 96, "sizes ABI");
_Static_assert(sizeof(aigpu_causal_arrays) == 20 * sizeof(void*), "arrays ABI");

static void dilation(void) {
  aigpu_causal_shape s = {
    .batches = 1, .tokens = 4, .input = 1, .output = 1, .groups = 1, .width = 2, .dilation = 2,
    .optional = BIT(AIGPU_CAUSAL_INITIAL) | BIT(AIGPU_CAUSAL_BIAS),
    .controls = AIGPU_CAUSAL_ENABLED | AIGPU_CAUSAL_RESET | AIGPU_CAUSAL_FINAL
              | AIGPU_CAUSAL_FINAL_UPSTREAM,
    .gradients = 15
  };
  aigpu_causal_sizes sizes;
  assert(!aigpu_causal_requirements(&s, &sizes));
  assert(sizes.workspace_bytes == 136 && sizes.staging_bytes == 60 && sizes.device_bytes == 264);
  assert(sizes.final_elements == 2 && sizes.result_elements == 4);
  float x[] = {2, 3, 4, 5};
  float filter[] = {3, 1};
  float bias = 1;
  float prior[] = {10, 20};
  float dy[] = {1, 4, 2, 3};
  float terminal[] = {4, 5};
  uint8_t enabled[] = {1, 0, 1, 1};
  uint8_t reset[] = {0, 1, 0, 0};
  float result[4], final[2], dx[4], dw[2], db, di[2];
  aigpu_causal_arrays arrays = {
    .inputs = {x, filter, &bias, prior}, .upstream = dy, .final_upstream = terminal,
    .enabled = enabled, .reset = reset, .result = result, .final_state = final,
    .derivatives = {dx, dw, &db, di}
  };
  assert(!aigpu_causal_host(&s, &arrays, 3));
  assert(result[0] == 33 && result[1] == 0 && result[2] == 65 && result[3] == 12);
  assert(final[0] == 4 && final[1] == 5);
  assert(dx[0] == 10 && dx[1] == 0 && dx[2] == 6 && dx[3] == 8);
  assert(di[0] == 3 && di[1] == 6 && dw[0] == 56 && dw[1] == 25 && db == 6);
  reset[2] = 1;
  assert(!aigpu_causal_host(&s, &arrays, 1));
  assert(result[0] == 33 && result[2] == 5 && result[3] == 6 && dx[0] == 1);
  assert(di[0] == 3 && di[1] == 0 && dw[0] == 10 && dw[1] == 25 && db == 6);
  memset(enabled, 0, sizeof(enabled));
  assert(!aigpu_causal_host(&s, &arrays, 37));
  assert(!memcmp(final, prior, sizeof(prior)) && !memcmp(di, terminal, sizeof(di)));
  assert(dw[0] == 0 && dw[1] == 0 && db == 0);
  for (size_t i = 0; i < 4; ++i) {
    assert(!dx[i] && !result[i]);
  }

  memset(enabled, 1, sizeof(enabled));
  assert(aigpu_causal_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  assert(aigpu_causal_requirements(&s, NULL) == AIGPU_FLASH_INVALID);
  assert(aigpu_causal_run(NULL, &s, &arrays) == AIGPU_FLASH_INVALID);
  assert(aigpu_causal_host(&s, &arrays, 0));
  arrays.final_state = dx + 2;
  assert(aigpu_causal_host(&s, &arrays, 1));
  arrays.final_state = final;
  arrays.derivatives[AIGPU_CAUSAL_BIAS] = x;
  assert(aigpu_causal_host(&s, &arrays, 1));
  arrays.derivatives[AIGPU_CAUSAL_BIAS] = &db;
  reset[1] = 2;
  assert(aigpu_causal_host(&s, &arrays, 1));
  reset[1] = 1;
  x[0] = NAN;
  assert(aigpu_causal_host(&s, &arrays, 1));
  x[0] = 2;
  dy[3] = FLT_MAX;
  assert(aigpu_causal_host(&s, &arrays, 1));
  assert(result[0] == 0 && final[1] == 20 && di[0] == 4 && dw[1] == 0);
  s.width = 1;
  sizes.device_bytes = 543;
  assert(aigpu_causal_requirements(&s, &sizes));
  assert(sizes.device_bytes == 543);
}

static void grouped(void) {
  aigpu_causal_shape s = {.batches = 1, .tokens = 1, .input = 4, .output = 2,
                          .groups = 2, .width = 1, .dilation = 1};
  float x[] = {1, 2, 3, 4};
  float filter[] = {7, -3, 2, 5};
  float result[2];
  aigpu_causal_arrays a = {.inputs = {x, filter}, .result = result};
  aigpu_causal_sizes sizes;
  assert(!aigpu_causal_requirements(&s, &sizes) && sizes.workspace_bytes == 0);
  assert(!aigpu_causal_host(&s, &a, 2));
  assert(result[0] == 1 && result[1] == 26);

  s.optional = BIT(AIGPU_CAUSAL_INPUT_GATE) | BIT(AIGPU_CAUSAL_GATE) | BIT(AIGPU_CAUSAL_RESIDUAL);
  s.input_activation = AIGPU_CAUSAL_RELU;
  s.beta = -1;
  float zero[] = {0, 0};
  float factors[] = {1, 0, -5, 1};
  a.inputs[AIGPU_CAUSAL_GATE] = zero;
  a.inputs[AIGPU_CAUSAL_INPUT_GATE] = factors;
  a.inputs[AIGPU_CAUSAL_RESIDUAL] = x;
  a.upstream = x;
  s.gradients = BIT(AIGPU_CAUSAL_GATE);
  float dg[2];
  a.derivatives[AIGPU_CAUSAL_GATE] = dg;
  for (int replay = 0; replay <= 1; ++replay) {
    s.controls = replay ? AIGPU_CAUSAL_RECOMPUTE : 0;
    assert(!aigpu_causal_requirements(&s, &sizes));
    assert(sizes.workspace_bytes == (replay ? 0 : 32));
    assert(!aigpu_causal_host(&s, &a, 5));
    assert(result[0] == -1 && result[1] == -2);
    assert(dg[0] == 7 && dg[1] == 40);
  }
}

int main(void) {
  dilation();
  grouped();
  puts("C17 causal history, dilation, masks, grouped gates and rollback passed");
  return 0;
}

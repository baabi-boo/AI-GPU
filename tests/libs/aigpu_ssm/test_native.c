// SPDX-License-Identifier: Apache-2.0
#include <aigpu_dnn/ssm/native.h>

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#define BIT(index) (1u << (index))

_Static_assert(sizeof(aigpu_ssm_shape) == 48, "shape ABI");
_Static_assert(sizeof(aigpu_ssm_sizes) == 112, "sizes ABI");
_Static_assert(sizeof(aigpu_ssm_arrays) == 24 * sizeof(void*), "arrays ABI");

static void integration(void) {
  aigpu_ssm_shape s = {
    .batches = 1, .tokens = 4, .channels = 1, .states = 1, .heads = 1, .groups = 1,
    .controls = AIGPU_SSM_EXACT_HOLD | AIGPU_SSM_FIXED_B | AIGPU_SSM_FIXED_C
              | AIGPU_SSM_ENABLED | AIGPU_SSM_RESET | AIGPU_SSM_FINAL | AIGPU_SSM_FINAL_UPSTREAM,
    .optional = BIT(AIGPU_SSM_BIAS) | BIT(AIGPU_SSM_SKIP) | BIT(AIGPU_SSM_INITIAL),
    .checkpoint = 2
  };
  s.gradients = s.optional | (BIT(AIGPU_SSM_SKIP) - 1);
  aigpu_ssm_sizes sizes;
  assert(!aigpu_ssm_requirements(&s, &sizes));
  assert(sizes.staging_bytes == 76 && sizes.workspace_bytes == 112 && sizes.device_bytes == 272);
  float x[] = {2, 3, 4, 5};
  float delta[] = {1, -1, 1, 1};
  float a = 0;
  float b = 2;
  float c = 3;
  float skip = 1;
  float bias = 0;
  float prior = 5;
  float seed[] = {1, 1, 1, 1};
  float terminal = 2;
  uint8_t enabled[] = {1, 0, 1, 1};
  uint8_t reset[] = {0, 1, 1, 0};
  float result[4], final, dx[4], dd[4], da, db, dc, ds, dbias, di;
  aigpu_ssm_arrays arrays = {
    .inputs = {x, delta, &a, &b, &c, &skip, &bias, NULL, &prior},
    .upstream = seed, .final_upstream = &terminal, .enabled = enabled, .reset = reset,
    .result = result, .final_state = &final,
    .derivatives = {dx, dd, &da, &db, &dc, &ds, &dbias, NULL, &di}
  };
  assert(!aigpu_ssm_host(&s, &arrays, 17));
  assert(result[0] == 29 && result[1] == 0 && result[2] == 28 && result[3] == 59 && final == 18);
  assert(dx[0] == 7 && dx[1] == 0 && dx[2] == 17 && dx[3] == 11);
  assert(dd[0] == 12 && dd[1] == 0 && dd[2] == 64 && dd[3] == 50);
  assert(da == 118 && db == 63 && dc == 35 && ds == 11 && dbias == 126 && di == 3);

  enabled[1] = 1;
  result[0] = 87;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  assert(result[0] == 87 && final == 18);
  enabled[1] = 0;
  a = 1;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  a = 0;
  reset[2] = 2;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  reset[2] = 1;
  arrays.final_state = result + 1;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  arrays.final_state = &final;
  arrays.derivatives[AIGPU_SSM_A] = delta + 1;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  arrays.derivatives[AIGPU_SSM_A] = &da;
  arrays.inputs[AIGPU_SSM_GATE] = x;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  arrays.inputs[AIGPU_SSM_GATE] = NULL;
  terminal = NAN;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  terminal = FLT_MAX;
  assert(aigpu_ssm_host(&s, &arrays, 1));
  assert(result[0] == 87 && db == 63 && final == 18 && dx[3] == 11);
  terminal = 2;

  memset(enabled, 0, sizeof(enabled));
  assert(!aigpu_ssm_host(&s, &arrays, 7));
  assert(final == prior && di == terminal && da == 0 && db == 0 && dc == 0);
  for (size_t i = 0; i < 4; ++i) {
    assert(result[i] == 0 && dx[i] == 0 && dd[i] == 0);
  }
  s.controls |= BIT(31);
  sizes.workspace_bytes = 1188;
  assert(aigpu_ssm_requirements(&s, &sizes));
  assert(sizes.workspace_bytes == 1188);
}

static void limits(void) {
  float x = 1, delta = -40, rate = 0, coefficient = 1, initial = 0, seed = 1e20f;
  float y, dd, da;
  aigpu_ssm_shape s = {
    .batches = 1, .tokens = 1, .channels = 1, .states = 1, .heads = 1, .groups = 1,
    .controls = AIGPU_SSM_EXACT_HOLD | AIGPU_SSM_SOFTPLUS,
    .optional = BIT(AIGPU_SSM_INITIAL),
    .gradients = BIT(AIGPU_SSM_A) | BIT(AIGPU_SSM_DELTA)
  };
  aigpu_ssm_arrays arrays = {
    .inputs = {&x, &delta, &rate, &coefficient, &coefficient, NULL, NULL, NULL, &initial},
    .result = &y, .upstream = &seed, .derivatives = {NULL, &dd, &da}
  };
  assert(aigpu_ssm_requirements(&s, NULL));
  assert(aigpu_ssm_host(&s, &arrays, 0));
  assert(aigpu_ssm_host(NULL, &arrays, 1));
  assert(aigpu_ssm_run(NULL, &s, &arrays));
  assert(!aigpu_ssm_host(&s, &arrays, 1));
  assert(fabs(dd - seed * exp(-40)) < 1e-4);
  assert(fabs(da - .5 * seed * exp(-80)) < 1e-21);
  assert(fabs(y - exp(-40)) < 1e-24);

  delta = .25f;
  rate = -3;
  x = 3 * 0x1p90f;
  initial = 0x1p90f;
  seed = 1;
  s.controls = AIGPU_SSM_EXACT_HOLD;
  assert(!aigpu_ssm_host(&s, &arrays, 1));
  assert(y == initial && dd == 0);

  s.controls = AIGPU_SSM_LOG_A | AIGPU_SSM_SOFTPLUS;
  rate = 700;
  delta = -700;
  initial = 1e10f;
  x = 0;
  for (int exact = 0; exact <= 1; ++exact) {
    s.controls |= exact ? AIGPU_SSM_EXACT_HOLD : 0;
    assert(!aigpu_ssm_host(&s, &arrays, 1));
    assert(fabs(y - initial / exp(1)) < 256);
    assert(da == -y && dd == -y);
    delta = -750;
    initial = 1e25f;
    assert(!aigpu_ssm_host(&s, &arrays, 1));
    assert(fabs(dd + initial * exp(-50)) < .001 && da == dd);
    delta = -700;
    initial = 1e10f;
  }
}

int main(void) {
  integration();
  limits();
  puts("C17 selective recurrence, disabled rows, reset, rollback and numerical limits passed");
  return 0;
}

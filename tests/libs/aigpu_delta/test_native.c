// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/delta/native.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>

static uint32_t bit(uint32_t operand) {
  return 1u << operand;
}

static void scalar(void) {
  aigpu_delta_shape shape = {1, 3, 1, 1, 1, 1, bit(AIGPU_DELTA_BETA) | bit(AIGPU_DELTA_INITIAL),
                             15 | bit(AIGPU_DELTA_INITIAL),
                             AIGPU_DELTA_FINAL | AIGPU_DELTA_FINAL_UPSTREAM
                             | AIGPU_DELTA_ENABLED | AIGPU_DELTA_RESET, 2, 1, 0};
  aigpu_delta_sizes sizes;
  assert(!aigpu_delta_requirements(&shape, &sizes));
  assert(sizes.final_elements == 1 && sizes.result_elements == 3);
  assert(sizes.staging_bytes == (4 + 13) * sizeof(float));
  float q[] = {1, 2, 3};
  float k[] = {.5f, .75f, 1};
  float v[] = {4, 5, 6};
  float beta[] = {1, 1, .5f};
  float dy[] = {2, 9, 1};
  uint8_t enabled[] = {1, 0, 1};
  uint8_t reset[] = {0, 1, 0};
  float initial = 4;
  float terminal = 4;
  float y[3], dq[3], dk[3], dv[3], db[3], di, state;
  aigpu_delta_arrays arrays = {{q, k, v, beta, NULL, NULL, NULL, &initial},
                               dy, &terminal, enabled, reset, y, &state,
                               {dq, dk, dv, db, NULL, NULL, NULL, &di}};
  assert(!aigpu_delta_host(&shape, &arrays, 5));
  assert(y[0] == 5 && y[1] == 0 && y[2] == 16.5f && state == 5.5f);
  assert(dq[0] == 10 && dq[1] == 0 && dq[2] == 5.5f);
  assert(dk[0] == 0 && dk[1] == 0 && dk[2] == -14);
  assert(dv[0] == 2.75f && dv[1] == 0 && dv[2] == 3.5f);
  assert(db[0] == 5.5f && db[1] == 0 && db[2] == 7 && di == 4.125f);
  reset[2] = 1;
  assert(!aigpu_delta_host(&shape, &arrays, 1));
  assert(y[2] == 9 && state == 3 && di == 1.5f);
  beta[1] = 3;
  state = 93;
  y[2] = 97;
  di = 95;
  assert(aigpu_delta_host(&shape, &arrays, 3) == AIGPU_FLASH_INVALID);
  assert(state == 93 && y[2] == 97 && di == 95);
  beta[1] = 2;
  arrays.final_state = dq;
  assert(aigpu_delta_host(&shape, &arrays, 1) == AIGPU_FLASH_INVALID);
  arrays.final_state = &state;
  enabled[0] = 2;
  assert(aigpu_delta_host(&shape, &arrays, 1) == AIGPU_FLASH_INVALID);
  enabled[0] = 1;
  q[1] = NAN;
  assert(aigpu_delta_host(&shape, &arrays, 1) == AIGPU_FLASH_NUMERIC);
  assert(state == 93 && y[2] == 97 && di == 95);
}

static void cancellation(void) {
  uint32_t optional = bit(AIGPU_DELTA_BETA) | bit(AIGPU_DELTA_INITIAL);
  aigpu_delta_shape shape = {1, 1, 1, 1, 1, 1, optional, optional, AIGPU_DELTA_SIGMOID_BETA, 0, 1, 0};
  float x = 1;
  float v = 0;
  float beta = 40;
  float init = 1e20f;
  float dy = init;
  float y, db, di;
  aigpu_delta_arrays arrays = {{&x, &x, &v, &beta, NULL, NULL, NULL, &init},
                               &dy, NULL, NULL, NULL, &y, NULL,
                               {NULL, NULL, NULL, &db, NULL, NULL, NULL, &di}};
  assert(!aigpu_delta_host(&shape, &arrays, 1));
  double expected = init * exp(-40);
  assert(fabs(y - expected) < 1e-4);
  assert(fabs(di - expected) < 1e-4);
  assert(fabs(db / (dy * expected) + 1) < 1e-6);

  shape.optional = 0;
  shape.gradients = 1;
  shape.controls = AIGPU_DELTA_NORMALIZE_Q;
  shape.epsilon = 1e-20f;
  float dq;
  aigpu_delta_arrays radial = {{&x, &x, &init}, &x, NULL, NULL, NULL, &y, NULL, {&dq}};
  assert(!aigpu_delta_host(&shape, &radial, 2));
  assert(y == init && fabs(dq - 1) < 1e-6);
}

static void normalized_residual(void) {
  uint32_t flag = bit(AIGPU_DELTA_INITIAL);
  aigpu_delta_shape shape = {1, 1, 1, 1, 2, 1, flag, flag, AIGPU_DELTA_NORMALIZE_K, 0, 1, 1e-20f};
  float q[] = {1, 0};
  float k[] = {1, 0};
  float init[] = {1e20f, 0};
  float dy = 1e20f;
  float v = 0;
  float y, di[2];
  aigpu_delta_arrays arrays = {{q, k, &v, NULL, NULL, NULL, NULL, init},
                               &dy, NULL, NULL, NULL, &y, NULL,
                               {NULL, NULL, NULL, NULL, NULL, NULL, NULL, di}};
  assert(!aigpu_delta_host(&shape, &arrays, 1));
  assert(fabs(y - 1) < 1e-6 && fabs(di[0] - 1) < 1e-6 && di[1] == 0);
  k[1] = 1e-10f;
  assert(!aigpu_delta_host(&shape, &arrays, 1));
  assert(fabs(y - 2) < 1e-6 && fabs(di[0] - 2) < 1e-6);
  assert(fabs(di[1] / 1e10 + 1) < 1e-6);

  q[0] = 0;
  q[1] = 1e10f;
  v = init[0];
  float beta = 1;
  float db;
  dy = 1;
  shape.optional |= bit(AIGPU_DELTA_BETA);
  shape.gradients = bit(AIGPU_DELTA_BETA);
  arrays.inputs[AIGPU_DELTA_BETA] = &beta;
  arrays.derivatives[AIGPU_DELTA_INITIAL] = NULL;
  arrays.derivatives[AIGPU_DELTA_BETA] = &db;
  for (int sign = 1; sign >= -1; sign -= 2) {
    assert(!aigpu_delta_host(&shape, &arrays, 1));
    assert(fabs(y - sign) < 1e-6 && fabs(db - sign) < 1e-6);
    k[0] *= -1;
    v *= -1;
  }
}

static void duration(void) {
  uint32_t enabled = bit(AIGPU_DELTA_DECAY) | bit(AIGPU_DELTA_LOG_A) | bit(AIGPU_DELTA_INITIAL);
  aigpu_delta_shape shape = {1, 1, 1, 1, 1, 1, enabled, enabled, AIGPU_DELTA_SOFTPLUS, 0, 1, 0};
  float initial = 1e10f;
  float rate = 1000;
  float dt = -1000;
  float x = 1;
  float zero = 0;
  float y, ddt, di, dr;
  aigpu_delta_arrays arrays = {{&x, &zero, &zero, NULL, &dt, NULL, NULL, &initial, &rate},
                               &x, NULL, NULL, NULL, &y, NULL,
                               {NULL, NULL, NULL, NULL, &ddt, NULL, NULL, &di, &dr}};
  assert(!aigpu_delta_host(&shape, &arrays, 1));
  double retain = exp(-1.);
  assert(fabs(di - retain) < 1e-7 && fabs(y / initial - retain) < 1e-7);
  assert(ddt == -y && dr == -y);
}

int main(void) {
  scalar();
  cancellation();
  normalized_residual();
  duration();
  puts("C17 delta masks, carry adjoints, sigmoid tails and duration limits passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/cross/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void dominance(void) {
  unsigned heads = (1u << AIGPU_CROSS_HEAD_SCALE) | (1u << AIGPU_CROSS_SLOPE);
  aigpu_cross_shape s = {1, 1, 2, 1, 2, 1, 1, 1, 1, 1, heads, heads | 3, 0,
                         UINT32_MAX, UINT32_MAX, 0, 1, 0, 0, 0};
  float x = 1, m[] = {0, 1e20f, -40, 0}, k[] = {1, 0}, v[] = {0, 1}, slope = 0;
  float y, dx, dm[4], dh, ds;
  aigpu_cross_arrays a = {{&x, m, &x, k, v, &x, [AIGPU_CROSS_HEAD_SCALE] = &x,
                           [AIGPU_CROSS_SLOPE] = &slope}, &x,
                          NULL, NULL, NULL, NULL, &y,
                          {&dx, dm, [AIGPU_CROSS_HEAD_SCALE] = &dh, [AIGPU_CROSS_SLOPE] = &ds}};
  float cancellation = -m[1];
  for (unsigned i = 0; i < 2; ++i) {
    s.controls = i ? AIGPU_CROSS_RECOMPUTE : 0;
    assert(!aigpu_cross_host(&s, &a, 3));
    double tail = exp(-40.);
    double expected = tail * m[1];
    assert(y == m[1]);
    assert(fabs(dm[0] - expected) < .001 && dm[0] == -dm[2]);
    assert(dm[1] == 1 && dm[3] == (float)tail);
    assert(fabs(dx - 40 * expected) < .01 && dx == dh && ds == -dm[0]);
    s.optional |= (1u << AIGPU_CROSS_RESIDUAL);
    a.inputs[AIGPU_CROSS_RESIDUAL] = &cancellation;
    assert(!aigpu_cross_host(&s, &a, 2));
    assert(fabs(y + expected) < .001);
    s.optional = heads;
    a.inputs[AIGPU_CROSS_RESIDUAL] = NULL;
  }
}

static void shift(void) {
  unsigned bk = 1u << AIGPU_CROSS_BK;
  aigpu_cross_shape s = {1, 1, 2, 1, 1, 1, 1, 1, 1, 1, bk, bk | 1, 0,
                         UINT32_MAX, UINT32_MAX, 0, 1, 0, 0, 0};
  float x = 1, m[] = {0, 1}, bias = 1e35f, y, dx, db;
  aigpu_cross_arrays a = {{&x, m, &x, &x, &x, &x, [AIGPU_CROSS_BK] = &bias}, &x,
                          NULL, NULL, NULL, NULL, &y, {&dx, [AIGPU_CROSS_BK] = &db}};
  assert(!aigpu_cross_host(&s, &a, 3));
  double p = 1 / (1 + exp(-1.));
  assert(y == (float)p && dx == (float)(p*(1-p)) && db == 0);
  s.cap = 1;
  assert(!aigpu_cross_host(&s, &a, 3));
  assert(y == .5f && dx == 0 && db == 0);
}

static void origin(void) {
  unsigned learn = 1u << AIGPU_CROSS_SLOPE;
  aigpu_cross_shape s = {1, 1, 3, 1, 1, 1, 1, 1, 1, 1, learn, learn, 0,
                         UINT32_MAX, UINT32_MAX, 0, 1, 0, 0, 0};
  float x = 0, w = 1, m[] = {1, -2, 1}, slope = 0, dy = 1e7f, y, ds;
  aigpu_cross_arrays a = {{&x, m, &w, &w, &w, &w, [AIGPU_CROSS_SLOPE] = &slope}, &dy,
                          NULL, NULL, NULL, NULL, &y, {[AIGPU_CROSS_SLOPE] = &ds}};
  assert(!aigpu_cross_host(&s, &a, 1));
  assert(y == 0 && ds == 0);
  s.offset = INT32_MAX;
  assert(!aigpu_cross_host(&s, &a, 3));
  assert(y == 0 && ds == 0);
  s.offset = INT32_MIN;
  slope = .625f;
  assert(!aigpu_cross_host(&s, &a, 3));
  float expected = y, gradient = ds;
  s.offset = 0;
  assert(!aigpu_cross_host(&s, &a, 1));
  assert(y == expected && ds == gradient);
}

static void empty(void) {
  unsigned opt = (1u << AIGPU_CROSS_BO) | (1u << AIGPU_CROSS_RESIDUAL)
               | (1u << AIGPU_CROSS_LAYER_SCALE);
  aigpu_cross_shape s = {2, 2, 1, 1, 1, 1, 1, 1, 1, 1, opt, opt | 3,
                         AIGPU_CROSS_SHARED | AIGPU_CROSS_KEYS | AIGPU_CROSS_QUERIES,
                         UINT32_MAX, UINT32_MAX, 0, 1, 0, 0, 0};
  uint8_t queries[] = {0, 1, 1, 0}, keys[] = {0, 1};
  float x[] = {1, 2, 3, 4}, w = 1, m = 5, bias = -3, scale = 2;
  float dy[] = {1, 2, 3, 4}, y[4], dx[4], dr[4], dm, db, ds;
  aigpu_cross_arrays a = {{x, &m, &w, &w, &w, &w, [AIGPU_CROSS_BO] = &bias,
                           [AIGPU_CROSS_RESIDUAL] = x, [AIGPU_CROSS_LAYER_SCALE] = &scale},
                          dy, queries, keys, NULL, NULL, y,
                          {dx, &dm, [AIGPU_CROSS_BO] = &db, [AIGPU_CROSS_RESIDUAL] = dr,
                           [AIGPU_CROSS_LAYER_SCALE] = &ds}};
  assert(!aigpu_cross_host(&s, &a, 11));
  assert(y[0] == 0 && y[1] == -4 && y[2] == 7 && y[3] == 0);
  assert(dr[0] == 0 && dr[1] == 2 && dr[2] == 3 && dr[3] == 0);
  assert(dm == 6 && db == 10 && ds == 0);
  for (unsigned i = 0; i < 4; ++i) {
    assert(!dx[i]);
  }
  keys[1] = 2;
  assert(aigpu_cross_host(&s, &a, 1));
  assert(y[2] == 7 && dm == 6);
  keys[1] = 0;
  assert(!aigpu_cross_host(&s, &a, 1));
  assert(y[2] == -3 && dm == 0 && ds == -15);
}

static void pullback(void) {
  aigpu_cross_shape s = {1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 2,
                         AIGPU_CROSS_RMS_MEMORY, 0, 0, 0, 1, 0, 1e-20f, 0};
  float x = 1, dy = 1e20f, y, dm;
  aigpu_cross_arrays a = {{&x, &x, &x, &x, &x, &x}, &dy, NULL, NULL, NULL, NULL, &y, {NULL, &dm}};
  assert(!aigpu_cross_host(&s, &a, 1));
  assert(y == 1 && dm == 1);
  s.controls = 0;
  s.epsilon = 0;
  a.inputs[AIGPU_CROSS_WO] = &dy;
  y = 42;
  assert(aigpu_cross_host(&s, &a, 1));
  assert(y == 42 && dm == 1);
  a.inputs[AIGPU_CROSS_WO] = &x;
  a.derivatives[1] = &y;
  assert(aigpu_cross_host(&s, &a, 1));
  assert(y == 42);
  a.derivatives[1] = &dm;
  a.result = &x;
  assert(aigpu_cross_host(&s, &a, 1));
  assert(dm == 1 && x == 1);
  a.result = &y;
  dy = FLT_MAX;
  assert(aigpu_cross_run(NULL, &s, &a));
  assert(!aigpu_cross_host(&s, &a, 4));
  assert(y == 1 && dm == FLT_MAX);
  assert(aigpu_cross_host(&s, &a, 0));
}

int main(void) {
  dominance();
  shift();
  origin();
  empty();
  pullback();
  puts("C17 grouped projection, dominant score, empty context and rollback passed");
  return 0;
}

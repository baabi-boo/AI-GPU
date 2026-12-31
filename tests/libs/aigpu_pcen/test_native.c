// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/pcen/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void feedback(void) {
  float one = 1, epsilon = 0x1p-80f, seed = 0x1p80f;
  float y, m, dx, da, ds, db, de;
  aigpu_pcen_shape s = {1, 1, 1, 0, 0, 248, 185, 1};
  aigpu_pcen_arrays a = {.input = &one, .smoothing = &one, .strength = &one, .bias = &one,
                         .exponent = &one, .epsilon = &epsilon, .upstream = &seed,
                         .result = &y, .final_state = &m, .d_input = &dx, .d_strength = &da,
                         .d_smoothing = &ds, .d_bias = &db, .d_epsilon = &de};
  assert(!aigpu_pcen_host(&s, &a, 2));
  assert(y == 1 && m == 1 && dx == 1 && da == -1 && ds == -seed && !db && de == -seed);
  s.flags = AIGPU_PCEN_PRIME;
  assert(!aigpu_pcen_host(&s, &a, 1));
  assert(!ds && da == -1 && dx == 1);
  s.flags |= AIGPU_PCEN_INITIAL;
  assert(aigpu_pcen_host(&s, &a, 1));
}

static void exponent_tail(void) {
  float one = 1, zero = 0, tiny = 0x1p-80f, seed = 0x1p80f, y, m, gradient;
  aigpu_pcen_shape s = {1, 1, 1, 0, 0, 0, AIGPU_PCEN_EXPONENT, 1};
  aigpu_pcen_arrays a = {.input = &one, .smoothing = &one, .strength = &zero, .bias = &tiny,
                         .exponent = &one, .epsilon = &one, .upstream = &seed,
                         .result = &y, .final_state = &m, .d_exponent = &gradient};
  assert(!aigpu_pcen_host(&s, &a, 1));
  assert(y == 1 && gradient == (float)(1-log(tiny)));
}

static void ties(void) {
  float x[] = {1, 2, 3}, ref[] = {4, 4, 2}, y[3], m[3], dx[3], dr[3];
  float one = 1;
  aigpu_pcen_shape s = {1, 1, 3, UINT32_MAX, AIGPU_PCEN_REFERENCE, 248, 3, 1};
  aigpu_pcen_arrays a = {.input = x, .reference = ref, .smoothing = &one, .strength = &one,
                         .bias = &one, .exponent = &one, .epsilon = &one, .upstream = x,
                         .result = y, .final_state = m, .d_input = dx, .d_reference = dr};
  assert(!aigpu_pcen_host(&s, &a, 5));
  assert(dr[0] == -14.f/25 && !dr[1] && !dr[2]);
  for (unsigned i = 0; i < 3; ++i) {
    assert(y[i] == x[i]/5 && dx[i] == y[i] && m[i] == 4);
  }
  s.radius = 1;
  assert(!aigpu_pcen_host(&s, &a, 1));
  assert(dr[0] == -.2f && dr[1] == -9.f/25 && !dr[2]);
}

static void reset(void) {
  float zero = 0, half = .5f, one = 1, x[] = {0, 0, 0}, y[3], trace[3];
  float initial = 4, terminal, seed = 16, gradient;
  uint32_t length = 3, restart[] = {0, 1, 0};
  aigpu_pcen_shape s = {1, 3, 1, 0, 110, 0, 4, 2};
  aigpu_pcen_arrays a = {.input = x, .initial = &initial, .smoothing = &half, .strength = &zero,
                         .bias = &one, .exponent = &one, .epsilon = &one, .upstream = x,
                         .final_upstream = &seed, .lengths = &length, .reset = restart,
                         .result = y, .final_state = &terminal, .trace = trace, .d_initial = &gradient};
  assert(!aigpu_pcen_host(&s, &a, 1));
  assert(trace[0] == 2 && trace[1] == 2 && trace[2] == 1 && terminal == 1 && gradient == 4);
  length = 0;
  restart[2] = 9;
  x[1] = -1;
  assert(!aigpu_pcen_host(&s, &a, 3));
  assert(!trace[0] && !trace[1] && !trace[2] && terminal == initial && gradient == seed);
  length = 3;
  assert(aigpu_pcen_host(&s, &a, 1));
  x[1] = 1;
  assert(aigpu_pcen_host(&s, &a, 1));
  assert(!trace[0] && !trace[1] && !trace[2] && terminal == initial && gradient == seed);
}

static void power_and_errors(void) {
  float large = 0x1p80f, one = 1, half = .5f, zero = 0, y, m;
  aigpu_pcen_shape s = {1, 1, 1, 0, 0, 0, 0, 0};
  aigpu_pcen_arrays a = {.input = &one, .smoothing = &one, .strength = &zero, .bias = &large,
                         .exponent = &half, .epsilon = &one, .result = &y, .final_state = &m};
  assert(!aigpu_pcen_host(&s, &a, 1));
  assert(y == 0x1p-41f && m == 1);
  a.smoothing = &zero;
  assert(aigpu_pcen_host(&s, &a, 1));
  a.smoothing = &one;
  a.strength = &one;
  a.reference = &zero;
  a.exponent = &one;
  a.input = &large;
  float epsilon = FLT_MIN;
  a.epsilon = &epsilon;
  s.flags = AIGPU_PCEN_REFERENCE;
  assert(aigpu_pcen_host(&s, &a, 1));
  assert(y == 0x1p-41f && m == 1);
  epsilon = NAN;
  assert(aigpu_pcen_host(&s, &a, 1));
  epsilon = 1;
  a.result = &m;
  assert(aigpu_pcen_host(&s, &a, 1));
  assert(aigpu_pcen_run(NULL, &s, &a));
}

int main(void) {
  feedback();
  exponent_tail();
  ties();
  reset();
  power_and_errors();
  puts("C17 PCEN self-reference, ties, resets, compression and rollback passed");
  return 0;
}

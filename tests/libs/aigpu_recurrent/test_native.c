// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/recurrent/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void gru(void) {
  aigpu_recurrent_shape s = {1, 1, 1, 1, 0, AIGPU_RECURRENT_GRU_AFTER, 0, 48, 52,
                             AIGPU_RECURRENT_FINAL, 0, 0, 0};
  float x = 0, wi[3] = {0}, wh[3] = {0, 0, 1}, bh[3] = {0, 0, 2}, initial = 1;
  float y, dy = 2, final, dh, dr[3], db[3];
  aigpu_recurrent_arrays a = {{&x, wi, wh, NULL, bh, &initial}, &dy, NULL, NULL, NULL,
                              &y, &final, {NULL, NULL, dr, NULL, db, &dh}};
  for (unsigned i = 0; i < 4; ++i) {
    int before = i & 1;
    s.cell = before ? AIGPU_RECURRENT_GRU_BEFORE : AIGPU_RECURRENT_GRU_AFTER;
    s.controls = AIGPU_RECURRENT_FINAL | (i & 2 ? AIGPU_RECURRENT_RECOMPUTE : 0);
    assert(!aigpu_recurrent_host(&s, &a, 7));
    double g = tanh(before ? 2.5 : 1.5);
    double derivative = 1 - g*g;
    assert(y == final && y == (float)(.5 + .5*g));
    assert(dr[0] == db[0] && dr[0] == (float)(derivative*(before ? .25 : .75)));
    assert(dr[1] == db[1] && dr[1] == (float)((1 - g)/2));
    assert(dr[2] == (float)(derivative*.5));
    assert(db[2] == (float)(derivative*(before ? 1 : .5)));
    assert(dh == (float)(1+derivative*.5));
  }
}

static void clipping(void) {
  aigpu_recurrent_shape s = {1, 1, 1, 1, 1, AIGPU_RECURRENT_LSTM, 0, 160, 160,
                             AIGPU_RECURRENT_FINAL | AIGPU_RECURRENT_FINAL_UPSTREAM,
                             0, .5f, .125f};
  float x = 0, w[4] = {0}, initial[] = {0, 1}, wp = 1;
  float y, dy = 2, final[2], seed[] = {3, 1}, ds[2], dp;
  aigpu_recurrent_arrays a = {{&x, w, w, NULL, NULL, initial, NULL, &wp},
                              &dy, seed, NULL, NULL, &y, final,
                              {[AIGPU_RECURRENT_INITIAL] = ds, [AIGPU_RECURRENT_WP] = &dp}};
  assert(!aigpu_recurrent_host(&s, &a, 5));
  assert(y == .125f && final[0] == y && final[1] == .5f);
  assert(!ds[0] && !ds[1] && !dp);
  s.projection_clip = 0;
  assert(!aigpu_recurrent_host(&s, &a, 1));
  assert(y == (float)(.5*tanh(.5)) && final[0] == y);
  assert(!ds[0] && !ds[1] && dp == (float)(2.5*tanh(.5)));
  s.cell_clip = 1;
  assert(!aigpu_recurrent_host(&s, &a, 2));
  assert(ds[1] == (float)(.5*(1 + 2.5*(1 - pow(tanh(.5), 2)))));
}

static void reverse(void) {
  aigpu_recurrent_shape s = {1, 4, 1, 1, 0, AIGPU_RECURRENT_RELU, AIGPU_RECURRENT_BOTH,
                             32, 33, 15, 0, 0, 0};
  float x[] = {1, 2, 3, 4}, w[] = {1, 1}, h[] = {2, 4};
  uint8_t enabled[] = {1, 0, 1, 1};
  uint8_t reset[] = {0, 1, 1, 0, 0, 1, 0, 0};
  float y[8], final[2], dy[] = {1, 2, 3, 4, 5, 6, 7, 8}, seed[] = {9, 10}, dx[4], dh[2];
  aigpu_recurrent_arrays a = {{x, w, w, NULL, NULL, h}, dy, seed, enabled, reset, y, final,
                              {dx, [AIGPU_RECURRENT_INITIAL] = dh}};
  assert(!aigpu_recurrent_host(&s, &a, 2));
  assert(y[0] == 3 && y[1] == 12 && !y[2] && !y[3]);
  assert(y[4] == 3 && y[5] == 11 && y[6] == 7 && y[7] == 8);
  assert(final[0] == 7 && final[1] == 12);
  assert(dh[0] == 1 && dh[1] == 26);
  assert(dx[0] == 13 && !dx[1] && dx[2] == 39 && dx[3] == 42);
  for (unsigned i = 0; i < 4; ++i) {
    enabled[i] = 0;
  }
  assert(!aigpu_recurrent_host(&s, &a, 7));
  for (unsigned i = 0; i < 8; ++i) {
    assert(y[i] == 0);
  }
  assert(final[0] == 2 && final[1] == 4 && dh[0] == 9 && dh[1] == 10);
  reset[7] = 2;
  assert(aigpu_recurrent_host(&s, &a, 7));
  assert(final[0] == 2 && dh[1] == 10);
}

static void carry_tail(void) {
  aigpu_recurrent_shape s = {1, 1, 1, 1, 0, AIGPU_RECURRENT_GRU_AFTER, 0, 40, 8, 0, 0, 0, 0};
  float x = 0, w[3] = {0}, bias[3] = {0, 0, 24}, h[2] = {1, 1};
  float y, dy = 1e20f, db[3], terminal[2], seed[] = {0, 1e20f};
  aigpu_recurrent_arrays a = {{&x, w, w, bias, NULL, h}, &dy, NULL, NULL, NULL, &y, NULL,
                              {[AIGPU_RECURRENT_BI] = db}};
  float expected = (float)(.5*dy/(1 + exp(48.)));
  assert(!aigpu_recurrent_host(&s, &a, 3));
  assert(db[1] == expected);
  s.cell = AIGPU_RECURRENT_GRU_BEFORE;
  h[0] = -1;
  bias[2] = -24;
  assert(!aigpu_recurrent_host(&s, &a, 1));
  assert(db[1] == -expected);
  s.cell = AIGPU_RECURRENT_COUPLED;
  s.controls = AIGPU_RECURRENT_FINAL | AIGPU_RECURRENT_FINAL_UPSTREAM;
  dy = bias[2] = 0;
  bias[1] = 24;
  a.final_upstream = seed;
  a.final_state = terminal;
  assert(!aigpu_recurrent_host(&s, &a, 2));
  assert(db[0] == expected);
}

static void saturation(void) {
  aigpu_recurrent_shape s = {1, 1, 1, 1, 0, AIGPU_RECURRENT_TANH, 0, 0, 1, 0, 0, 0, 0};
  float x = 24, w = 1, y, dy = 1e20f, dx;
  aigpu_recurrent_arrays a = {{&x, &w, &w}, &dy, NULL, NULL, NULL, &y, NULL, {&dx}};
  assert(!aigpu_recurrent_host(&s, &a, 1));
  assert(y == 1 && dx == (float)(dy*4.*exp(-48.)));
  s.cell = AIGPU_RECURRENT_RELU;
  dy = FLT_MAX;
  w = 2;
  assert(aigpu_recurrent_host(&s, &a, 1));
  assert(y == 1 && dx > 0 && dx < 1);
  assert(aigpu_recurrent_host(&s, &a, 0));
  assert(aigpu_recurrent_run(NULL, &s, &a));
  a.derivatives[0] = &y;
  assert(aigpu_recurrent_host(&s, &a, 1));
  assert(y == 1);
}

int main(void) {
  gru();
  clipping();
  reverse();
  saturation();
  carry_tail();
  puts("C17 reset conventions, recurrent carries, clipping, saturation and rollback passed");
  return 0;
}

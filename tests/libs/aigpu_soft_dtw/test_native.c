// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/soft_dtw/native.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>

static void uniform(void) {
  float x[] = {0, 0}, gamma = 1, gaps[] = {0, 0}, one = 1;
  float loss, visits[4], dg[2], dt;
  aigpu_soft_dtw_shape s = {1, 2, 2, 1, UINT32_MAX, 40, 40, AIGPU_DTW_SUM};
  aigpu_soft_dtw_arrays a = {.left = x, .right = x, .gamma = &gamma, .gaps = gaps, .upstream = &one,
                             .loss = &loss, .alignment = visits, .d_gaps = dg, .d_gamma = &dt};
  assert(!aigpu_soft_dtw_host(&s, &a, 2));
  assert(loss == (float)-log(3.) && dt == loss);
  assert(visits[0] == 1 && visits[1] == 1.f/3 && visits[2] == visits[1] && visits[3] == 1);
  assert(dg[0] == 2.f/3 && dg[1] == dg[0]);
  gamma = 0;
  assert(aigpu_soft_dtw_host(&s, &a, 2));
  assert(loss == dt && dt == (float)-log(3.));
  s.gradients = AIGPU_DTW_D_GAPS;
  a.d_gamma = NULL;
  assert(!aigpu_soft_dtw_host(&s, &a, 2));
  assert(!loss && !dg[0] && !dg[1] && !visits[1] && !visits[2]);
  assert(visits[0] == 1 && visits[3] == 1);
}

static void tail(void) {
  float x[] = {0, 0}, gamma = 1, gaps[] = {20, 20}, seed = 1e20f;
  float loss, visits[4], dg[2], dt;
  aigpu_soft_dtw_shape s = {1, 2, 2, 1, 1, 40, 40, AIGPU_DTW_SUM};
  aigpu_soft_dtw_arrays a = {.left = x, .right = x, .gamma = &gamma, .gaps = gaps, .upstream = &seed,
                             .loss = &loss, .alignment = visits, .d_gaps = dg, .d_gamma = &dt};
  assert(!aigpu_soft_dtw_host(&s, &a, 3));
  double mass = exp(-40.);
  assert(loss == (float)-log1p(2*mass) && dg[0] == (float)(2*mass*seed));
  assert(visits[1] == (float)mass && visits[2] == visits[1] && dg[1] == dg[0]);
  assert(dt == (float)(-82*mass*seed));
  s.radius = 0;
  assert(!aigpu_soft_dtw_host(&s, &a, 1));
  assert(!dt && !loss && !dg[0] && !dg[1]);
}

static void blocked(void) {
  float x[] = {1, 4}, y[] = {2, 3}, gamma = .25f, seed = .5f;
  float loss = 99, visits[4], dx[2], dy[2];
  uint32_t mask[] = {1, 1, 0, 0}, left = 2, right = 2;
  aigpu_soft_dtw_shape s = {1, 2, 2, 1, 1, 35, 3, AIGPU_DTW_ROWS};
  aigpu_soft_dtw_arrays a = {.left = x, .right = y, .gamma = &gamma, .upstream = &seed,
                             .mask = mask, .left_lengths = &left, .right_lengths = &right,
                             .loss = &loss, .alignment = visits, .d_left = dx, .d_right = dy};
  assert(aigpu_soft_dtw_host(&s, &a, 1));
  assert(loss == 99);
  s.flags |= AIGPU_DTW_ZERO_INFINITY;
  assert(!aigpu_soft_dtw_host(&s, &a, 1));
  assert(!loss && !dx[0] && !dx[1] && !dy[0] && !dy[1]);
  mask[3] = 2;
  assert(aigpu_soft_dtw_host(&s, &a, 1));
  left = 1;
  assert(!aigpu_soft_dtw_host(&s, &a, 1));
  assert(loss == 5 && dx[0] == -3 && !dx[1] && dy[0] == 1 && dy[1] == 2);
  assert(visits[0] == 1 && visits[1] == 1 && !visits[2] && !visits[3]);
  left = right = 0;
  s.flags &= ~AIGPU_DTW_ZERO_INFINITY;
  assert(!aigpu_soft_dtw_host(&s, &a, 4));
  assert(!loss && !dx[0] && !dx[1] && !dy[0] && !dy[1]);
  right = 3;
  assert(aigpu_soft_dtw_host(&s, &a, 1));
  assert(aigpu_soft_dtw_run(NULL, &s, &a));
}

static void single_path(void) {
  float x[] = {0, 1}, y[] = {2, 2, 0, 4};
  float gamma = 1, seed = -2, gaps[] = {1, 2}, metric[] = {2, 1};
  float loss, dx[2], dm[2], dg[2];
  aigpu_soft_dtw_shape s = {1, 1, 2, 2, 1, 268, 13, AIGPU_DTW_MEAN};
  aigpu_soft_dtw_arrays a = {.left = x, .right = y, .gamma = &gamma, .upstream = &seed,
                             .metric = metric, .gaps = gaps, .loss = &loss, .d_left = dx,
                             .d_metric = dm, .d_gaps = dg};
  assert(!aigpu_soft_dtw_host(&s, &a, 1));
  assert(loss == 10 && dx[0] == 4 && dx[1] == 4 && dm[0] == -4 && dm[1] == -8);
  assert(!dg[0] && dg[1] == -2);
  a.loss = &gamma;
  assert(aigpu_soft_dtw_host(&s, &a, 1));
  a.loss = &loss;
  gamma = NAN;
  assert(aigpu_soft_dtw_host(&s, &a, 1));
  assert(loss == 10);
}

int main(void) {
  uniform();
  tail();
  blocked();
  single_path();
  puts("C17 soft DTW path mass, hard ties, entropy tails and rollback passed");
  return 0;
}

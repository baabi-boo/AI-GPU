// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/contrast/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void diagonal(void) {
  float one = 1, left[] = {1, 0, 0, 1}, right[] = {1, 0, 0, 1};
  float loss, statistics[24], dx[4], dy[4], ds;
  aigpu_contrast_shape s = {2, 2, 2, AIGPU_CONTRAST_DOT, AIGPU_CONTRAST_STATS, 7,
                            .5f, .5f, 0, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = left, .right = right, .scale = &one, .upstream = &one,
                             .loss = &loss, .statistics = statistics, .d_left = dx,
                             .d_right = dy, .d_scale = &ds};
  aigpu_contrast_sizes sizes;
  assert(!aigpu_contrast_requirements(&s, &sizes));
  assert(sizes.pairs == 4 && sizes.rows == 4 && sizes.statistics_elements == 24);
  assert(!aigpu_contrast_host(&s, &a, 4));
  float residual = (float)(1./(1+exp(1.)));
  assert(loss == (float)log1p(exp(-1.)) && ds == -residual);
  for (unsigned i = 0; i < 4; ++i) {
    assert(statistics[6*i] == loss && statistics[6*i+1] == 1);
    assert(statistics[6*i+2] == i%2 && statistics[6*i+5] == 1);
    assert(statistics[6*i+3] == statistics[6*i+4]);
    assert(dx[i] == dy[i] && dx[i] == (i == 0 || i == 3 ? -.5f : .5f)*residual);
  }
  s.similarity = AIGPU_CONTRAST_DISTANCE;
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(loss == (float)log1p(exp(-1.)) && ds == -residual);
}

static void tails(void) {
  uint32_t labels[] = {0, 1};
  float x = 1, w[] = {0, -40}, seed = 1e20f, loss, dx, dw[2], ds;
  float bias[] = {0x1p90f, 0x1p90f}, db[2];
  aigpu_contrast_shape s = {1, 2, 1, AIGPU_CONTRAST_DOT, 5, 39, 1, 0, 0, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = &x, .right = w, .scale = &x, .right_bias = bias,
                             .upstream = &seed, .left_ids = labels, .right_ids = labels,
                             .loss = &loss, .d_left = &dx, .d_right = dw, .d_scale = &ds,
                             .d_right_bias = db};
  for (unsigned i = 0; i < 2; ++i) {
    assert(!aigpu_contrast_host(&s, &a, 3));
    double residual = seed*exp(-40.);
    assert(loss == (float)log1p(exp(-40.)));
    assert(db[0] == dw[0] && db[1] == dw[1] && dw[0] == -(float)residual);
    assert(dw[1] == -dw[0] && dx == ds && dx == (float)(-40*residual));
    s.flags |= AIGPU_CONTRAST_SET;
  }
}

static void flat(void) {
  uint32_t labels[] = {0, 0, 0};
  float x = 1, seed = 0x1p80f, w[] = {0, 0x1p-80f}, loss, dw[2];
  aigpu_contrast_shape s = {1, 2, 1, 0, AIGPU_CONTRAST_IDS, AIGPU_CONTRAST_D_RIGHT,
                            1, 0, 0, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = &x, .right = w, .scale = &x, .upstream = &seed,
                             .left_ids = labels, .right_ids = labels, .loss = &loss, .d_right = dw};
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(dw[0] == -.25f && dw[1] == .25f);
  s.flags |= AIGPU_CONTRAST_SET;
  assert(!aigpu_contrast_host(&s, &a, 3));
  assert(!loss && !dw[0] && !dw[1]);
  s.smoothing = .5f;
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(dw[0] == -.125f && dw[1] == .125f);
}

static void common_offset(void) {
  uint32_t labels[] = {0, 1, 2};
  float x = 0, one = 1, w[] = {0x1p80f, 0x1p80f, 0x1p80f}, loss, dx;
  aigpu_contrast_shape s = {1, 3, 1, 0, AIGPU_CONTRAST_IDS, AIGPU_CONTRAST_D_LEFT,
                            1, 0, 0, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = &x, .right = w, .scale = &one, .upstream = &one,
                             .left_ids = labels, .right_ids = labels, .loss = &loss, .d_left = &dx};
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(!dx && loss == (float)log(3.));
  s.similarity = AIGPU_CONTRAST_DISTANCE;
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(!dx && loss == (float)log(3.));
  s.similarity = AIGPU_CONTRAST_COSINE;
  s.epsilon = 0x1p-80f;
  s.right_rows = 2;
  x = 1;
  w[0] = 1;
  w[1] = 0;
  float seed = 0x1p80f;
  a.upstream = &seed;
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(dx == (float)(-1./(1 + exp(1.))));
}

static void radial(void) {
  uint32_t labels[] = {0, 1};
  float x[] = {1, 1}, w[] = {1, 1, 0, 0}, one = 1, seed = 0x1p80f, loss, dx[2];
  aigpu_contrast_shape s = {1, 2, 2, AIGPU_CONTRAST_COSINE, AIGPU_CONTRAST_IDS,
                            AIGPU_CONTRAST_D_LEFT, 1, 0, 0x1p-80f, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = x, .right = w, .scale = &one, .upstream = &seed,
                             .left_ids = labels, .right_ids = labels, .loss = &loss, .d_left = dx};
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(dx[0] == dx[1] && dx[0] == (float)(-.25/(1+exp(1.))));
}

static void guards(void) {
  uint32_t label = 0, other = 1;
  float x = 1, loss = 9, statistics[12] = {9};
  aigpu_contrast_shape s = {1, 1, 1, 0, 577, 0, 1, 1, 0, 0, 0, 0};
  aigpu_contrast_arrays a = {.left = &x, .right = &x, .scale = &x, .left_ids = &label,
                             .right_ids = &other, .loss = &loss, .statistics = statistics};
  assert(aigpu_contrast_host(&s, &a, 1));
  assert(loss == 9 && statistics[0] == 9);
  other = label = UINT32_MAX;
  assert(!aigpu_contrast_host(&s, &a, 1));
  assert(!loss && !statistics[0] && statistics[2] == -1 && statistics[8] == -1);
  x = 0;
  assert(aigpu_contrast_host(&s, &a, 1));
  x = NAN;
  assert(aigpu_contrast_host(&s, &a, 1));
  x = 1;
  a.loss = statistics;
  assert(aigpu_contrast_host(&s, &a, 1));
  a.loss = &x;
  assert(aigpu_contrast_host(&s, &a, 1));
  assert(aigpu_contrast_run(NULL, &s, &a));
  assert(aigpu_contrast_host(&s, &a, 0));
}

int main(void) {
  diagonal();
  tails();
  flat();
  common_offset();
  radial();
  guards();
  puts("C17 contrastive gradients, saturated probabilities, tied logits and rollback passed");
  return 0;
}

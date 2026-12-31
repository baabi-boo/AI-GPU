// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/rnnt/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void repeats(void) {
  uint32_t frames = 1, n = 2, labels[] = {1, 1};
  float x[] = {-1, -2, -3, -4, -5, -6}, loss, blank[3], label[3], dy = 2, dx[6];
  aigpu_rnnt_shape s = {1, 1, 2, 2, 0, 0, AIGPU_RNNT_LOG_PROBS, 0, AIGPU_CTC_MEAN,
                        AIGPU_RNNT_POSTERIOR, AIGPU_RNNT_D_SCORES, 1, 1, 0, 0, 0};
  aigpu_rnnt_arrays a = {.scores = x, .upstream = &dy, .targets = labels, .input_lengths = &frames,
                         .target_lengths = &n, .loss = &loss, .blank_posterior = blank,
                         .label_posterior = label, .d_scores = dx};
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(loss == 5.5f && !blank[0] && !blank[1] && blank[2] == 1);
  assert(label[0] == 1 && label[1] == 1 && !label[2]);
  for (unsigned i = 0; i < 6; ++i) {
    assert(dx[i] == -(i == 1 || i == 3 || i == 4));
  }
  s.kind = AIGPU_RNNT_PROJECTED;
  assert(!aigpu_rnnt_host(&s, &a, 2));
  for (unsigned i = 0; i < 6; ++i) {
    assert(dx[i] == (float)(exp(x[i]) - (i == 1 || i == 3 || i == 4)));
  }
  frames = 0;
  assert(aigpu_rnnt_host(&s, &a, 1));
  assert(loss == 5.5f && blank[2] == 1);
  s.flags |= AIGPU_RNNT_ZERO_INFINITY;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(!loss && !blank[2] && !label[1] && !dx[1]);
  n = 0;
  s.flags = AIGPU_RNNT_POSTERIOR;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(!loss && !dx[0]);
}

static void rare(void) {
  uint32_t frames = 2, n = 0;
  float scores[] = {0, -40, 0, -40}, weights = 1e20f, dy = 1, loss, dx[4], dw;
  aigpu_rnnt_shape s = {1, 2, 2, 0, 0, 0, AIGPU_RNNT_LOGITS, 0, AIGPU_CTC_SUM,
                        AIGPU_RNNT_WEIGHTS, AIGPU_RNNT_D_WEIGHTS | AIGPU_RNNT_D_SCORES,
                        2, 1, 0, 0, 0};
  aigpu_rnnt_arrays a = {.scores = scores, .weights = &weights, .upstream = &dy,
                         .input_lengths = &frames, .target_lengths = &n, .loss = &loss,
                         .d_scores = dx, .d_weights = &dw};
  assert(!aigpu_rnnt_host(&s, &a, 1));
  double p = exp(-40);
  assert(loss == (float)(2*weights*p) && dw == (float)(2*p));
  assert(dx[0] == (float)(-weights*p) && dx[1] == -dx[0]);
  assert(dx[2] == dx[0] && dx[3] == dx[1]);
  weights = 0;
  a.d_scores = NULL;
  s.stride = 0;
  s.gradients = AIGPU_RNNT_D_WEIGHTS;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(!loss && dw == (float)(2*p));
}

static void joint(void) {
  uint32_t frames = 1, empty = 0;
  float x = 24, y = 0, weight[] = {0, 1}, bias[] = {0, -1}, dx, dy, dw[2], seed = 1e20f, loss;
  aigpu_rnnt_shape s = {1, 1, 2, 0, 1, 0, AIGPU_RNNT_JOINT, AIGPU_RNNT_TANH, AIGPU_CTC_SUM,
                        AIGPU_RNNT_BIAS, 14, 1, 1, 0, 0, 0};
  aigpu_rnnt_arrays a = {.encoder = &x, .predictor = &y, .projection = weight, .bias = bias,
                         .input_lengths = &frames, .target_lengths = &empty, .upstream = &seed,
                         .loss = &loss, .d_encoder = &dx, .d_predictor = &dy, .d_projection = dw};
  assert(!aigpu_rnnt_host(&s, &a, 3));
  assert(loss == (float)log(2.));
  assert(dx == (float)(seed*2.*exp(-48.)) && dy == dx);
  assert(dw[0] == -.5f*seed && dw[1] == .5f*seed);
  s.activation = AIGPU_RNNT_LINEAR;
  s.cap = 0x1p81f;
  x = 1;
  bias[0] = bias[1] = 0x1p80f;
  seed = 1;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  double slope = 1/(cosh(.5)*cosh(.5));
  assert(loss == (float)log1p(exp(slope)) && dx == (float)(slope/(1+exp(-slope))));
  assert(dy == dx && dw[1] == dx && dw[0] == -dx);
}

static void common_projection(void) {
  uint32_t frames = 1, empty = 0;
  float x = 0, weights[] = {0x1p80f, 0x1p80f, 0x1p80f};
  float dx, dy, seed = 1, loss;
  aigpu_rnnt_shape s = {1, 1, 3, 0, 1, 0, AIGPU_RNNT_JOINT, AIGPU_RNNT_LINEAR, AIGPU_CTC_SUM,
                        0, AIGPU_RNNT_D_ENCODER | AIGPU_RNNT_D_PREDICTOR, 1, 1, 0, 0, 0};
  aigpu_rnnt_arrays a = {.encoder = &x, .predictor = &x, .projection = weights,
                         .input_lengths = &frames, .target_lengths = &empty, .upstream = &seed,
                         .loss = &loss, .d_encoder = &dx, .d_predictor = &dy};
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(loss == (float)log(3.) && dx == 0 && dy == 0);
  s.cap = 2;
  x = 0x1p-80f;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(loss == (float)log(3.) && dx == 0 && dy == 0);
  float bias[] = {0, 0x1p-80f, 0x1p-80f};
  s.flags |= AIGPU_RNNT_BIAS;
  a.bias = bias;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  double slope = -tanh(1.)/(cosh(1.)*cosh(1.));
  assert(dx == (float)(2*slope/3) && dy == dx);
  seed = -1;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(dx == (float)(-2*slope/3) && dy == dx);
}

static void windows(void) {
  uint32_t frames = 2, label = 1, first = 1, stop = 2;
  float x[8] = {0}, loss, p[4], q[4];
  aigpu_rnnt_shape s = {1, 2, 2, 1, 0, 0, AIGPU_RNNT_LOGITS, 0, AIGPU_CTC_ROWS,
                        AIGPU_RNNT_WINDOWS | AIGPU_RNNT_POSTERIOR, 0, 1, 1, 0, .75f, 0};
  aigpu_rnnt_arrays a = {.scores = x, .targets = &label, .input_lengths = &frames,
                         .target_lengths = &label, .first = &first, .stop = &stop, .loss = &loss,
                         .blank_posterior = p, .label_posterior = q};
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(loss == (float)(3*log(2.)+.75));
  assert(p[0] == 1 && !p[1] && !p[2] && p[3] == 1);
  assert(!q[0] && !q[1] && q[2] == 1 && !q[3]);
  stop = 1;
  assert(aigpu_rnnt_host(&s, &a, 1));
  assert(q[2] == 1 && p[3] == 1);
  s.flags |= AIGPU_RNNT_ZERO_INFINITY;
  assert(!aigpu_rnnt_host(&s, &a, 1));
  assert(!loss && !q[2] && !p[3]);
  stop = 0;
  assert(aigpu_rnnt_host(&s, &a, 1));
  stop = 2;
  x[0] = NAN;
  assert(aigpu_rnnt_host(&s, &a, 1));
  x[0] = -FLT_MAX;
  x[1] = FLT_MAX;
  assert(aigpu_rnnt_host(&s, &a, 1));
  assert(!loss && !p[3] && !q[2]);
  x[0] = x[1] = 0;
  a.loss = x;
  assert(aigpu_rnnt_host(&s, &a, 1));
  assert(aigpu_rnnt_run(NULL, &s, &a));
  assert(aigpu_rnnt_host(&s, &a, 0));
}

int main(void) {
  repeats();
  rare();
  joint();
  common_projection();
  windows();
  puts("C17 transducer same-frame repeats, joint saturation, rare gradients and windows passed");
  return 0;
}

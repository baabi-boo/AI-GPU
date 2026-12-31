// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/ctc/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void tiny(void) {
  uint32_t t = 1, n = 1, label = 1;
  float x[] = {-40, 0, -40, 0};
  float loss, dx[4], weight = 1e20f, dy = 1, dw;
  aigpu_ctc_shape s = {1, 2, 2, 1, 0, AIGPU_CTC_LOGITS, AIGPU_CTC_ROWS,
                       AIGPU_CTC_WEIGHTS | AIGPU_CTC_D_SCORES | AIGPU_CTC_D_WEIGHTS,
                       1, 0, 1, 0};
  aigpu_ctc_arrays a = {x, &label, &t, &n, NULL, NULL, &weight, NULL, &dy,
                        &loss, NULL, dx, &dw, NULL};
  assert(!aigpu_ctc_host(&s, &a, 9));
  double q = exp(-40);
  assert(loss == (float)(weight*log1p(q)) && dw == (float)log1p(q));
  assert(dx[0] == (float)(weight*q) && dx[1] == -dx[0]);
  assert(!dx[2] && !dx[3]);

  // The only rejected transcript is two blanks. Its probability
  // is below one ulp of either summand in the loss.
  weight = 1e38f;
  t = 2;
  for (s.stride = 1; s.stride <= 2; ++s.stride) {
    assert(!aigpu_ctc_host(&s, &a, 2));
    assert(loss == (float)(weight*q*q) && dw == (float)(q*q));
    assert(dx[0] == loss && dx[1] == -loss);
    assert(dx[2] == loss && dx[3] == -loss);
  }
  weight = 0;
  s.stride = 1;
  assert(!aigpu_ctc_host(&s, &a, 1));
  assert(!loss && dw == (float)(q*q));
  assert(!dx[0] && !dx[1] && !dx[2] && !dx[3]);
}

static void all_blank(void) {
  uint32_t t[] = {0, 2, 1}, n[] = {0, 0, 0};
  float x[12] = {0}, posterior[12], bias[] = {FLT_MAX, FLT_MAX};
  float loss[3], dy[] = {5, -4, 1}, db[2];
  aigpu_ctc_shape s = {3, 2, 2, 0, 1, AIGPU_CTC_LOGITS, AIGPU_CTC_ROWS,
                       AIGPU_CTC_BIAS | AIGPU_CTC_D_BIAS | AIGPU_CTC_POSTERIOR, 2, 0, 1, 0};
  aigpu_ctc_arrays a = {x, NULL, t, n, NULL, NULL, NULL, bias, dy, loss, posterior,
                        NULL, NULL, db};
  x[4] = x[6] = x[8] = 1;
  assert(!aigpu_ctc_host(&s, &a, 2));
  assert(!loss[0] && loss[1] == 2 * loss[2] && loss[2] == (float)log1p(exp(1)));
  assert(db[0] == (float)(-7 / (1 + exp(-1))) && db[1] == -db[0]);
  for (unsigned i = 0; i < 12; ++i) {
    assert(posterior[i] == (i == 5 || i == 7 || i == 9));
  }
  s.flags = 0;
  s.classes = 1;
  s.blank = 0;
  s.stride = 0;
  a.bias = a.upstream = NULL;
  a.d_bias = a.posterior = NULL;
  assert(!aigpu_ctc_host(&s, &a, 2));
  assert(!loss[0] && !loss[1] && !loss[2]);
}

static void centered_cap(void) {
  uint32_t frames = 1, empty = 0;
  float x[] = {1, 0}, bias[] = {0x1p80f, 0x1p80f}, dy = 1, dx[2], loss;
  aigpu_ctc_shape s = {1, 1, 2, 0, 1, AIGPU_CTC_LOGITS, AIGPU_CTC_ROWS,
                       AIGPU_CTC_BIAS | AIGPU_CTC_D_SCORES, 1, 0, 1, 0x1p81f};
  aigpu_ctc_arrays a = {x, NULL, &frames, &empty, NULL, NULL, NULL, bias, &dy,
                        &loss, NULL, dx, NULL, NULL};
  double slope = 1 / (cosh(.5)*cosh(.5));
  assert(!aigpu_ctc_host(&s, &a, 1));
  assert(loss == (float)log1p(exp(slope)));
  assert(dx[0] == (float)(slope/(1 + exp(-slope))) && dx[1] == -dx[0]);
}

static void repeated(void) {
  uint32_t n = 2, t = 3, labels[] = {2, 2};
  float x[9] = {0}, loss, posterior[9], dx[9], dy = 1;
  aigpu_ctc_shape s = {1, 3, 3, 2, 1, AIGPU_CTC_LOG_PROBS, AIGPU_CTC_MEAN,
                       AIGPU_CTC_D_SCORES | AIGPU_CTC_POSTERIOR, 2, 0, 1, 0};
  aigpu_ctc_arrays a = {x, labels, &t, &n, NULL, NULL, NULL, NULL, &dy, &loss, posterior,
                        dx, NULL, NULL};
  x[2] = -1e12f;
  x[4] = -100;
  x[8] = -200;
  assert(!aigpu_ctc_host(&s, &a, 3));
  assert(loss == (float)(.5*(300.-x[2])));
  for (unsigned i = 0; i < 9; ++i) {
    assert(posterior[i] == (i == 2 || i == 4 || i == 8));
    assert(dx[i] == -.5f * posterior[i]);
  }
  t = 2;
  assert(aigpu_ctc_host(&s, &a, 1));
  assert(posterior[4] == 1 && dx[8] == -.5f);
  s.flags |= AIGPU_CTC_ZERO_INFINITY;
  assert(!aigpu_ctc_host(&s, &a, 1));
  assert(!loss);
  for (unsigned i = 0; i < 9; ++i) {
    assert(!posterior[i] && !dx[i]);
  }
  x[0] = 1;
  assert(aigpu_ctc_host(&s, &a, 1));
  x[0] = 0;
  labels[1] = 1;
  assert(aigpu_ctc_host(&s, &a, 1));
}

static void invalid(void) {
  uint32_t one = 1;
  float x[] = {FLT_MAX, -FLT_MAX}, loss = 17, dx[] = {9, 9}, dy = 0;
  aigpu_ctc_shape s = {1, 1, 2, 1, 0, AIGPU_CTC_LOGITS, AIGPU_CTC_SUM,
                       AIGPU_CTC_D_SCORES, 1, 0, 1, 0};
  aigpu_ctc_arrays a = {x, &one, &one, &one, NULL, NULL, NULL, NULL, &dy, &loss,
                        NULL, dx, NULL, NULL};
  assert(aigpu_ctc_host(&s, &a, 3));
  assert(dx[0] == 9 && dx[1] == 9 && loss == 17);
  x[0] = x[1] = 0;
  assert(aigpu_ctc_run(NULL, &s, &a));
  assert(aigpu_ctc_host(&s, &a, 0));
  a.d_scores = x;
  assert(aigpu_ctc_host(&s, &a, 1));
  a.d_scores = &loss;
  assert(aigpu_ctc_host(&s, &a, 1));
  a.d_scores = dx;
  a.bias = x;
  assert(aigpu_ctc_host(&s, &a, 1));
  a.bias = NULL;
  dy = NAN;
  assert(aigpu_ctc_host(&s, &a, 1));
  assert(loss == 17 && dx[1] == 9);
  aigpu_ctc_sizes sizes;
  assert(!aigpu_ctc_requirements(&s, &sizes));
  assert(sizes.states == 3 && sizes.target_elements == 1);
  s.kind = UINT32_MAX;
  assert(aigpu_ctc_requirements(&s, &sizes));
  assert(sizes.states == 3 && sizes.target_elements == 1);
  assert(aigpu_ctc_requirements(&s, NULL));
}

int main(void) {
  tiny();
  all_blank();
  centered_cap();
  repeated();
  invalid();
  puts("C17 CTC rare rejection, empty and repeated labels, guarded results and overflow passed");
  return 0;
}

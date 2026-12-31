// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/lm/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static void tied_rows(void) {
  const float x[] = {0, 2, 1, 0};
  const float w[] = {0, 1, 2, 1, 0, 1};
  const float bias[] = {0, 0, 0};
  const float upstream[] = {3, -1};
  uint32_t labels[] = {1, UINT32_MAX};
  aigpu_lm_shape shape = {
    .rows = 2, .classes = 3, .width = 2, .chunk = 2, .ignore = UINT32_MAX, .scale = 0.5f,
    .flags = AIGPU_LM_BIAS | AIGPU_LM_LOGITS | AIGPU_LM_PREDICTION | AIGPU_LM_LOG_PARTITION
           | AIGPU_LM_D_INPUT | AIGPU_LM_D_WEIGHT | AIGPU_LM_D_BIAS
  };
  float loss[2], logits[6], partition[2], dx[4], dw[6], db[3];
  uint32_t ids[2];
  aigpu_lm_summary report;
  aigpu_lm_arrays arrays = {
    .input = x, .weight = w, .bias = bias, .labels = labels, .upstream = upstream, .loss = loss,
    .logits = logits, .prediction = ids, .log_partition = partition, .summary = &report,
    .d_input = dx, .d_weight = dw, .d_bias = db
  };
  aigpu_lm_sizes sizes;
  assert(!aigpu_lm_requirements(&shape, &sizes));
  assert(sizes.input == 4 && sizes.weight == 6 && sizes.logits == 6);
  assert(sizes.prediction == 2 && sizes.log_partition == 2 && sizes.loss == 2 && sizes.upstream == 2);
  assert(sizes.chunk == 2 && sizes.blocks == 2);
  assert(sizes.workspace_bytes == 4 * 104 + 2 * (96 + 40) + 96 + 4 * 24 + 4 * 64);
  assert(sizes.staging_bytes == 72 + 4 * (2 + 2 + 6 + 2 + 4 + 6 + 3));
  assert(sizes.device_bytes == sizes.workspace_bytes + sizes.staging_bytes + 4 * (4 + 6 + 3 + 2 + 2));
  assert(!aigpu_lm_host(&shape, &arrays, 7));
  assert(fabs(loss[0] - log(3)) < 1e-6 && loss[1] == 0);
  assert(fabs(report.hard_nll - log(3)) < 1e-14 && report.loss.objective == report.hard_nll);
  assert(report.loss.active == 1 && report.loss.ignored == 1 && report.loss.correct == 0);
  assert(ids[0] == 0 && ids[1] == 1);
  assert(fabs(partition[0] - (1 + log(3))) < 1e-6 && fabs(partition[1] - log(exp(1) + 2)) < 1e-6);
  const float expected[] = {1, 1, 1, 0, 1, 0};
  assert(!memcmp(logits, expected, sizeof(logits)));
  assert(dx[0] == -2 && dx[1] == 0 && dx[2] == 0 && dx[3] == 0);
  for (unsigned i = 0; i < 3; ++i) {
    assert(db[i] == (i == 1 ? -2 : 1) && dw[2 * i] == 0 && dw[2 * i + 1] == db[i]);
  }
  ids[0] = 99;
  loss[1] = 99;
  report.loss.active = 99;
  arrays.d_bias = dx + 1;
  assert(aigpu_lm_host(&shape, &arrays, 3) == AIGPU_FLASH_INVALID);
  arrays.d_bias = db;
  arrays.logits = NULL;
  assert(aigpu_lm_host(&shape, &arrays, 3) != 0);
  arrays.logits = logits;
  labels[0] = 3;
  assert(aigpu_lm_host(&shape, &arrays, 3) == AIGPU_FLASH_INVALID);
  labels[0] = 0;
  assert(aigpu_lm_host(NULL, &arrays, 1) != 0 && aigpu_lm_host(&shape, NULL, 1) != 0);
  assert(aigpu_lm_run(NULL, &shape, &arrays) != 0 && aigpu_lm_host(&shape, &arrays, 0) != 0);
  assert(aigpu_lm_requirements(NULL, &sizes) != 0 && aigpu_lm_requirements(&shape, NULL) != 0);
  assert(ids[0] == 99 && loss[1] == 99 && report.loss.active == 99);
  shape.chunk = 4;
  aigpu_lm_sizes saved = sizes;
  assert(aigpu_lm_requirements(&shape, &sizes) != 0 && !memcmp(&saved, &sizes, sizeof(sizes)));
}

static void tails(void) {
  const float x = 0;
  float w[] = {0x1p100f, 0x1p100f};
  float bias[] = {0, -40};
  const uint32_t id = 0;
  const float sample = 1e20f;
  float upstream = 1, loss, dx, db[2];
  aigpu_lm_shape s = {
    .rows = 1, .width = 1, .classes = 2, .chunk = 1, .scale = 1, .ignore = 11,
    .reduction = AIGPU_CE_SUM, .flags = AIGPU_LM_BIAS | AIGPU_LM_D_BIAS
                                    | AIGPU_LM_SAMPLE_WEIGHTS | AIGPU_LM_D_INPUT
  };
  aigpu_lm_summary summary;
  aigpu_lm_arrays a = {
    .input = &x, .weight = w, .bias = bias, .sample_weights = &sample, .labels = &id,
    .loss = &loss, .d_input = &dx, .d_bias = db, .summary = &summary, .upstream = &upstream
  };
  for (s.chunk = 1; s.chunk <= 2; ++s.chunk) {
    assert(!aigpu_lm_host(&s, &a, UINT32_MAX));
    assert(loss == (float)(sample * log1p(exp(-40))));
    assert(db[1] == (float)(sample * exp(-40)) && db[0] == -db[1] && dx == 0);
    assert(summary.hard_nll > 0 && summary.loss.correct == 1);
  }
  s.chunk = 0;
  s.z_loss = 1;
  assert(!aigpu_lm_host(&s, &a, 1));
  assert(dx == (float)(2 * w[0] * log1p(exp(-40)) * sample));
  w[1] = -w[0];
  upstream = FLT_MAX;
  loss = 91;
  dx = 92;
  summary.hard_nll = 93;
  assert(aigpu_lm_host(&s, &a, 1) == AIGPU_FLASH_NUMERIC);
  assert(loss == 91 && dx == 92 && summary.hard_nll == 93);
}

static void compensated(void) {
  const float big = 0x1p100f;
  const float x[] = {big, 2, -big, 3};
  const float w[] = {1, 1, 1, 0, 1, 1, 0, 1};
  const float bias[] = {0, -big};
  const uint32_t id = 1;
  float logits[2], loss;
  aigpu_lm_shape s = {
    .rows = 1, .classes = 2, .width = 4, .flags = AIGPU_LM_LOGITS | AIGPU_LM_BIAS,
    .ignore = 100, .scale = 1
  };
  aigpu_lm_summary summary;
  aigpu_lm_arrays a = {
    .input = x, .weight = w, .bias = bias, .labels = &id, .logits = logits, .loss = &loss,
    .summary = &summary
  };
  assert(!aigpu_lm_host(&s, &a, 1));
  assert(logits[0] == 2 && logits[1] == 5 && loss == (float)log1p(exp(-3)));
}

int main(void) {
  tied_rows();
  tails();
  compensated();
  puts("C17 fused LM head, tie order, tails and rollback passed");
  return 0;
}

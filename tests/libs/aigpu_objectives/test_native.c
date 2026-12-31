// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/objectives/native.h"

#include <float.h>
#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#define CHECK(test) do { \
  if (!(test)) { \
    fprintf(stderr, "%s:%d: %s (%s)\n", __FILE__, __LINE__, #test, aigpu_flash_error()); \
    return 1; \
  } \
} while (0)

static int hard_labels(void) {
  aigpu_ce_shape shape = {
    .rows = 3, .classes = 2, .ignore = 17, .scale = 1, .reduction = AIGPU_CE_LABEL_MEAN,
    .flags = AIGPU_CE_CLASS_WEIGHTS | AIGPU_CE_SAMPLE_WEIGHTS | AIGPU_CE_PROBABILITIES | AIGPU_CE_D_LOGITS
  };
  aigpu_ce_sizes sizes;
  CHECK(aigpu_ce_requirements(NULL, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_requirements(&shape, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_requirements(&shape, &sizes) == AIGPU_FLASH_OK);
  CHECK(sizes.matrix_elements == 6 && sizes.loss_elements == 1 && sizes.upstream_elements == 1);
  CHECK(sizes.device_bytes == sizes.arena_bytes + sizes.record_bytes + sizes.label_bytes);
  CHECK(sizes.record_bytes == 3*40+96 && sizes.label_bytes == 3*4);
  uint32_t labels[] = {1, 17, 0};
  float logits[6] = {0};
  float samples[] = {2, 3, 1};
  float weights[] = {2, 3};
  float probabilities[6], gradients[6], loss, upstream = 4;
  aigpu_ce_summary summary;
  aigpu_ce_arrays arrays = {
    .logits = logits, .labels = labels, .class_weights = weights, .sample_weights = samples,
    .upstream = &upstream, .loss = &loss, .probabilities = probabilities, .d_logits = gradients,
    .summary = &summary
  };
  CHECK(aigpu_ce_run(NULL, &shape, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_host(&shape, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_host(&shape, &arrays, 0) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_ce_host(&shape, &arrays, 5) == AIGPU_FLASH_OK);
  CHECK(loss == (float)log(2.0) && summary.denominator == 8 && summary.sample_weights == 3);
  CHECK(summary.active == 2 && summary.ignored == 1 && summary.correct == 1);
  CHECK(!memcmp(gradients, (float[]){1.5f, -1.5f, 0, 0, -.5f, .5f}, sizeof(gradients)));
  CHECK(!memcmp(probabilities, (float[]){.5f, .5f, 0, 0, .5f, .5f}, sizeof(probabilities)));

  // The smoothing term alone can have nonzero entropy with a zero
  // hard-label denominator. The mean and derivatives are still zero.
  weights[1] = 0;
  labels[2] = 1;
  shape.smoothing = .5f;
  CHECK(aigpu_ce_host(&shape, &arrays, 2) == AIGPU_FLASH_OK);
  CHECK(summary.entropy > 0 && !summary.denominator && !summary.objective && !loss);
  for (size_t i = 0; i < 6; ++i) {
    CHECK(!gradients[i]);
  }

  labels[0] = labels[2] = shape.ignore;
  for (uint32_t reduction = AIGPU_CE_SUM; reduction <= AIGPU_CE_LABEL_MEAN; ++reduction) {
    shape.reduction = reduction;
    CHECK(aigpu_ce_host(&shape, &arrays, 4) == AIGPU_FLASH_OK);
    CHECK(summary.ignored == 3 && !summary.active && !summary.correct && !loss);
    CHECK(summary.denominator == (reduction == AIGPU_CE_SUM));
    for (size_t i = 0; i < 6; ++i) {
      CHECK(!gradients[i] && !probabilities[i]);
    }
  }
  return 0;
}

static int extreme_means(void) {
  aigpu_ce_shape shape = {
    .rows = 1, .classes = 2, .ignore = UINT32_MAX, .scale = 1, .reduction = AIGPU_CE_LABEL_MEAN,
    .flags = AIGPU_CE_SAMPLE_WEIGHTS | AIGPU_CE_CLASS_WEIGHTS | AIGPU_CE_D_LOGITS
  };
  uint32_t label = 0;
  float logits[] = {0, 0};
  float weights[] = {FLT_TRUE_MIN, 1};
  float sample = FLT_TRUE_MIN;
  float loss, upstream = 1;
  float dx[2];
  aigpu_ce_arrays arrays = {
    .logits = logits, .labels = &label, .sample_weights = &sample, .class_weights = weights,
    .upstream = &upstream, .loss = &loss, .d_logits = dx
  };
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(loss == (float)log(2.) && dx[0] == -.5f && dx[1] == .5f);
  weights[0] = sample = FLT_MAX;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(loss == (float)log(2.) && dx[0] == -.5f && dx[1] == .5f);
  return 0;
}

static int weighted_masses(void) {
  aigpu_ce_shape shape = {
    .rows = 1, .classes = 2, .ignore = UINT32_MAX, .scale = 1, .reduction = AIGPU_CE_SUM,
    .flags = AIGPU_CE_DENSE | AIGPU_CE_CLASS_WEIGHTS | AIGPU_CE_D_MASS
  };
  float logits[] = {0, -40};
  float masses[] = {0, 1};
  float weights[] = {1e20f, 0};
  float dm[2], loss, upstream = 1;
  aigpu_ce_arrays arrays = {
    .logits = logits, .mass = masses, .class_weights = weights, .upstream = &upstream,
    .loss = &loss, .d_mass = dm
  };
  double cost = weights[0] * log1p(exp(-40.));
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(!loss && dm[0] == (float)cost && !dm[1]);
  masses[0] = .5f;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(loss == (float)(cost / 3.) && dm[0] == (float)(cost / 2.25) && dm[1] == (float)(-cost / 4.5));
  masses[0] = 1;
  masses[1] = .5f;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(loss == (float)(2. * cost / 3.) && dm[0] == (float)(cost / 4.5) && dm[1] == (float)(-cost / 2.25));
  return 0;
}

static int rare_classes(void) {
  aigpu_ce_shape shape = {
    .rows = 1, .classes = 2, .ignore = UINT32_MAX, .scale = 1, .reduction = AIGPU_CE_SUM,
    .flags = AIGPU_CE_SAMPLE_WEIGHTS | AIGPU_CE_D_LOGITS
  };
  float logits[] = {0, -40};
  float samples = 1e20f, loss, upstream = 1;
  float dx[2];
  uint32_t label = 0;
  aigpu_ce_arrays arrays = {
    .logits = logits, .labels = &label, .sample_weights = &samples, .upstream = &upstream,
    .loss = &loss, .d_logits = dx
  };
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  float expected = (float)(samples * exp(-40));
  CHECK(loss == expected && dx[0] == -expected && dx[1] == expected);

  float masses[] = {1, 1e-20f};
  float dm[2];
  shape.flags |= AIGPU_CE_DENSE | AIGPU_CE_D_MASS;
  arrays.labels = NULL;
  arrays.mass = masses;
  arrays.d_mass = dm;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(fabsf(dm[0] + 40.f) < 1e-5f && dm[1] == samples * 40.f);

  // Force a late overflow only in the target derivative. No partial
  // result, including an already-computed logit derivative, may escape.
  masses[0] = 1e-19f;
  masses[1] = 0;
  dm[0] = dm[1] = loss = dx[0] = dx[1] = 31;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_NUMERIC);
  CHECK(dm[0] == 31 && dm[1] == 31 && loss == 31 && dx[0] == 31 && dx[1] == 31);
  masses[0] = 0;
  CHECK(aigpu_ce_host(&shape, &arrays, 1) == AIGPU_FLASH_INVALID);
  return 0;
}

int main(void) {
  _Static_assert(sizeof(aigpu_ce_shape) == 40, "classification shape ABI");
  _Static_assert(sizeof(aigpu_ce_sizes) == 56, "allocation sizes ABI");
  _Static_assert(sizeof(aigpu_ce_summary) == 64, "statistics ABI");
  _Static_assert(offsetof(aigpu_ce_arrays, loss) == 9 * sizeof(void*), "destination pointer ABI");
  CHECK(hard_labels() == 0);
  CHECK(rare_classes() == 0);
  CHECK(extreme_means() == 0);
  CHECK(weighted_masses() == 0);
  puts("C17 classification reductions, tiny probabilities and late overflow publication passed");
  return 0;
}

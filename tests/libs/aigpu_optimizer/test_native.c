// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/optim/native.h"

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

static int groups(void) {
  _Static_assert(sizeof(aigpu_opt_shape) == 40, "optimizer shape");
  _Static_assert(sizeof(aigpu_opt_group) == 80, "group table");
  _Static_assert(sizeof(aigpu_opt_sizes) == 56, "workspace");
  _Static_assert(sizeof(aigpu_opt_summary) == 80, "gradient statistics");
  _Static_assert(offsetof(aigpu_opt_arrays, summary) == 5 * sizeof(void*), "summary pointer");
  aigpu_opt_shape shape = {
    .rows = 1, .cols = 5, .groups = 3,
    .norm = AIGPU_OPT_L2, .loss_scale = 2, .max_norm = 2.5f, .max_value = 4
  };
  aigpu_opt_group ranges[] = {
    {.end = 1, .step = 2, .algorithm = AIGPU_OPT_SGD, .learning_rate = 1,
     .beta1 = .5, .flags = AIGPU_OPT_NESTEROV},
    {.end = 3, .algorithm = AIGPU_OPT_HOLD},
    {.end = 5, .step = 1, .algorithm = AIGPU_OPT_LION, .learning_rate = .5,
     .beta1 = .5, .beta2 = .75, .weight_decay = .25}
  };
  aigpu_opt_sizes sizes = {0};
  CHECK(aigpu_opt_requirements(NULL, ranges, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_requirements(&shape, NULL, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_requirements(&shape, ranges, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_requirements(&shape, ranges, &sizes) == AIGPU_FLASH_OK);
  CHECK(sizes.states == AIGPU_OPT_FIRST && sizes.elements == 5);
  CHECK(sizes.group_bytes == 240 && sizes.gradient_bytes == 20);
  CHECK(sizes.device_bytes == sizes.arena_bytes + sizes.reduction_bytes + 260);

  float x[] = {1, 2, 3, 4, 5};
  float g[] = {6, INFINITY, NAN, -16, 0};
  float v[] = {1, 1, 1, 2, 1};
  aigpu_opt_summary stats;
  aigpu_opt_arrays arrays = {.parameter = x, .gradient = g, .first = v, .summary = &stats};
  CHECK(aigpu_opt_run(NULL, &shape, ranges, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_host(NULL, ranges, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_host(&shape, NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_host(&shape, ranges, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 0) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 7) == AIGPU_FLASH_OK);
  CHECK(stats.active == 3 && !stats.nonfinite && !stats.skipped);
  CHECK(stats.first_nonfinite == UINT64_MAX && stats.clamped == 1);
  CHECK(stats.l1 == 7 && stats.l2 == 5 && stats.maximum == 4 && stats.norm == 5);
  CHECK(stats.coefficient == .5);
  CHECK(x[0] == -1.5f && v[0] == 2);
  CHECK(x[1] == 2 && x[2] == 3 && v[1] == 1 && v[2] == 1);
  CHECK(x[3] == 3.5f && x[4] == 3.875f && v[3] == 1 && v[4] == .75f);

  float saved_x[5], saved_v[5];
  memcpy(saved_x, x, sizeof(x));
  memcpy(saved_v, v, sizeof(v));
  g[4] = -INFINITY;
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 3) == AIGPU_FLASH_NUMERIC);
  CHECK(stats.first_nonfinite == UINT64_MAX);
  shape.flags = AIGPU_OPT_ALLOW_SKIP;
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 3) == AIGPU_FLASH_OK);
  CHECK(stats.nonfinite == 1 && stats.skipped && stats.first_nonfinite == 4 && !stats.coefficient);
  CHECK(!memcmp(saved_x, x, sizeof(x)) && !memcmp(saved_v, v, sizeof(v)));
  g[4] = FLT_MAX;
  shape.loss_scale = .5f;
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 1) == AIGPU_FLASH_OK);
  CHECK(stats.nonfinite == 1 && stats.skipped && stats.first_nonfinite == 4);
  CHECK(!memcmp(saved_x, x, sizeof(x)) && !memcmp(saved_v, v, sizeof(v)));
  ranges[2].algorithm = AIGPU_OPT_SGD;
  ranges[2].beta2 = 0;
  ranges[2].learning_rate = FLT_MAX;
  shape.max_value = shape.max_norm = 0;
  shape.loss_scale = 1;
  stats.active = 123;
  CHECK(aigpu_opt_host(&shape, ranges, &arrays, 2) == AIGPU_FLASH_NUMERIC);
  CHECK(stats.active == 123 && !memcmp(saved_x, x, sizeof(x)) && !memcmp(saved_v, v, sizeof(v)));
  return 0;
}

static int scaling(void) {
  aigpu_opt_scaling policy = {.minimum = .5f, .maximum = 9, .growth = 2, .backoff = .25f, .interval = 2};
  aigpu_opt_scale_state state = {.scale = 3};
  CHECK(aigpu_opt_advance(NULL, 0, &state) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_advance(&policy, 0, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_advance(&policy, 2, &state) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_opt_advance(&policy, 0, &state) == AIGPU_FLASH_OK);
  CHECK(state.scale == 3 && state.tracker == 1);
  CHECK(aigpu_opt_advance(&policy, 0, &state) == AIGPU_FLASH_OK);
  CHECK(state.scale == 6 && !state.tracker);
  CHECK(aigpu_opt_advance(&policy, 0, &state) == AIGPU_FLASH_OK);
  CHECK(aigpu_opt_advance(&policy, 0, &state) == AIGPU_FLASH_OK);
  CHECK(state.scale == 9 && !state.tracker);
  for (unsigned i = 0; i < 3; ++i) {
    CHECK(aigpu_opt_advance(&policy, 1, &state) == AIGPU_FLASH_OK);
  }
  CHECK(state.scale == .5f && !state.tracker);
  policy.growth = policy.maximum = FLT_MAX;
  policy.interval = 1;
  state.scale = FLT_MAX;
  CHECK(aigpu_opt_advance(&policy, 0, &state) == AIGPU_FLASH_OK);
  CHECK(state.scale == FLT_MAX && !state.tracker);
  policy.backoff = NAN;
  CHECK(aigpu_opt_advance(&policy, 1, &state) == AIGPU_FLASH_NUMERIC);
  CHECK(state.scale == FLT_MAX && !state.tracker);
  return 0;
}

int main(void) {
  CHECK(!groups() && !scaling());
  puts("C17 in-place optimizer, loss scaling, overflow skips and atomic publication passed");
  return 0;
}

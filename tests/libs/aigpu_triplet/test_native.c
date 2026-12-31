// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/triplet/native.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>

static void supplied(void) {
  float x[] = {0, 2, 3}, margin = 2, one = 1, loss, report[8], dx[3], dm;
  uint32_t triples[] = {0, 1, 2};
  aigpu_triplet_shape s = {3, 1, 1, 0, 0, 0, 64, 9, 0, 0};
  aigpu_triplet_arrays a = {.input = x, .margin = &margin, .upstream = &one, .tuples = triples,
                            .loss = &loss, .report = report, .d_input = dx, .d_margin = &dm};
  assert(!aigpu_triplet_host(&s, &a, 4));
  assert(!loss && !dm && !dx[0] && !dx[1] && !dx[2] && !report[7]);
  s.flags |= AIGPU_TRIPLET_SWAP;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(loss == 5 && report[3] == 1 && report[4] == 4 && report[5] == 1);
  assert(dm == 1 && dx[0] == -4 && dx[1] == 6 && dx[2] == -2);
  s.distance = AIGPU_TRIPLET_EUCLIDEAN;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(loss == 3 && dx[0] == -1 && dx[1] == 2 && dx[2] == -1);
  s.flags = AIGPU_TRIPLET_REPORT;
  margin = 1;
  x[1] = 1;
  x[2] = 2;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(!loss && !dm && !report[7] && !dx[0] && !dx[1] && !dx[2]);
  triples[1] = 2;
  assert(aigpu_triplet_host(&s, &a, 2));
  assert(!loss && !dm && !dx[0]);
  triples[1] = UINT32_MAX;
  assert(aigpu_triplet_host(&s, &a, 1));
  triples[0] = triples[2] = UINT32_MAX;
  assert(!aigpu_triplet_host(&s, &a, 3));
  assert(!loss && !dm && report[0] == -1);
}

static void ties(void) {
  float x[] = {0, 2, -2, 1, 2, -3}, margin = 1, loss, report[48];
  uint32_t labels[] = {0, 0, 0, 1, 1, UINT32_MAX-1};
  uint32_t groups[] = {0, 0, 1, 0, 1, 1};
  aigpu_triplet_shape s = {6, 1, 6, 1, 2, 2, 64, 0, 0, 0};
  aigpu_triplet_arrays a = {.input = x, .margin = &margin, .labels = labels, .loss = &loss,
                            .report = report};
  assert(!aigpu_triplet_host(&s, &a, 3));
  assert(report[1] == 1 && report[2] == 3 && report[40] == -1);
  s.flags |= AIGPU_TRIPLET_GROUPS;
  s.mining = AIGPU_TRIPLET_SEMI;
  a.groups = groups;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(report[1] == 2 && report[2] == 5 && !report[7]);
  labels[5] = UINT32_MAX;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(report[2] == 4);
  s.mining = AIGPU_TRIPLET_SEMI_ONLY;
  assert(!aigpu_triplet_host(&s, &a, 2));
  assert(report[0] == -1);
  s.flags |= AIGPU_TRIPLET_STRICT;
  assert(aigpu_triplet_host(&s, &a, 1));
}

static void offsets(void) {
  float x[] = {0, 0, 0x1p80f, 2, 0x1p80f, 1}, margin = 1, one = 1, loss, gradient[2], dx[6];
  uint32_t triples[] = {0, 1, 2};
  float metric[] = {1, 1};
  aigpu_triplet_shape s = {3, 2, 1, 0, 0, 0, 1, 3, 0, 0};
  aigpu_triplet_arrays a = {.input = x, .margin = &margin, .metric = metric, .upstream = &one,
                            .tuples = triples, .loss = &loss, .d_metric = gradient, .d_input = dx};
  assert(!aigpu_triplet_host(&s, &a, 4));
  assert(loss == 4 && !gradient[0] && gradient[1] == 3 && !dx[0] && dx[1] == -2);
  s.distance = AIGPU_TRIPLET_EUCLIDEAN;
  margin = 0;
  assert(!aigpu_triplet_host(&s, &a, 1));
  assert(loss == 3*0x1p-81f);
  metric[0] = -1;
  assert(aigpu_triplet_host(&s, &a, 2));
  assert(aigpu_triplet_run(NULL, &s, &a));
}

int main(void) {
  supplied();
  ties();
  offsets();
  puts("C17 triplet swap, semi-hard boundaries, common offsets and rejection passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/embedding/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static void weighted(void) {
  const float table[8][2] = {{8, 6}, {0}, {3, 4}, {0, -3}, {0}, {-1, 1}, {9, 9}, {0}};
  const uint32_t ids[] = {2, 2, 0, 5, 3, 2, 0};
  uint32_t offsets[] = {0, 4, 4, 7};
  float samples[] = {1, -2, 99, 0, 2, -.5f, 5};
  const float upstream[] = {2, 3, 100, 90, 1, -1};
  float output[6], gradient[14], ds[7], updated[14];
  uint32_t rows[7];
  aigpu_emb_summary counts;
  aigpu_emb_shape shape = {
    .rows = 8, .width = 2, .tokens = 7, .bags = 3, .mode = AIGPU_EMB_SUM,
    .flags = AIGPU_EMB_TABLE_GRAD | AIGPU_EMB_SAMPLE_GRAD | AIGPU_EMB_WEIGHTED
           | AIGPU_EMB_PADDING | AIGPU_EMB_RENORM | AIGPU_EMB_SPARSE | AIGPU_EMB_FREQUENCY,
    .max_norm = 5, .order = 2
  };
  aigpu_emb_arrays arrays = {
    .table = table, .indices = ids, .offsets = offsets, .samples = samples,
    .upstream = upstream, .output = output, .d_table = gradient, .d_samples = ds,
    .row_ids = rows, .updated = updated, .summary = &counts
  };
  aigpu_emb_sizes sizes;
  assert(!aigpu_emb_requirements(&shape, &sizes));
  assert(sizes.table_bytes == sizeof(table) && !sizes.scale_bytes);
  assert(sizes.output == 6 && sizes.d_table == 14 && sizes.updated == 14);
  assert(sizes.row_ids == 7 && sizes.d_samples == 7 && !sizes.source);
  assert(!aigpu_emb_host(&shape, &arrays, 32));
  assert(counts.active == 5 && counts.unique == 3 && counts.touched == 4);
  assert(counts.peak_norm == 10 && counts.clipped == 1 && counts.empty_bags == 1);
  const float expected[] = {-3, -4, 0, 0, -1.5f, -8};
  const float dx[14] = {-2.5f / 3, -2.5f / 3, 2, -2};
  const float dw[] = {18, 18, 0, 1, 3, -1, 0};
  const float after[14] = {3, 4, 0, -3, -1, 1, 4, 3};
  const uint32_t order[] = {2, 3, 5, 0, UINT32_MAX, UINT32_MAX, UINT32_MAX};
  assert(!memcmp(expected, output, sizeof(output)));
  assert(!memcmp(dx, gradient, sizeof(dx)));
  assert(!memcmp(dw, ds, sizeof(dw)));
  assert(!memcmp(after, updated, sizeof(after)));
  assert(!memcmp(order, rows, sizeof(rows)));
  assert(!counts.reserved);
  assert(table[0][0] == 8 && table[0][1] == 6);

  counts.active = 17;
  output[0] = 12;
  offsets[2] = 3;
  assert(aigpu_emb_host(&shape, &arrays, 2) == AIGPU_FLASH_INVALID);
  offsets[2] = 4;
  samples[0] = NAN;
  assert(aigpu_emb_host(&shape, &arrays, 1) == AIGPU_FLASH_NUMERIC);
  samples[0] = FLT_MAX;
  assert(aigpu_emb_host(&shape, &arrays, 1) == AIGPU_FLASH_NUMERIC);
  samples[0] = 1;
  assert(counts.active == 17 && output[0] == 12 && !memcmp(dx, gradient, sizeof(dx)));
  arrays.d_table = updated + 1;
  assert(aigpu_emb_host(&shape, &arrays, 1) == AIGPU_FLASH_INVALID);
  assert(aigpu_emb_host(&shape, &arrays, 0) == AIGPU_FLASH_INVALID);
  assert(aigpu_emb_run(NULL, &shape, &arrays) != 0);
  assert(aigpu_emb_requirements(NULL, &sizes) != 0);
  assert(aigpu_emb_requirements(&shape, NULL) != 0);
  assert(aigpu_emb_host(&shape, NULL, 1) != 0);
  assert(aigpu_emb_host(NULL, &arrays, 1) != 0);
}

static void maximum(void) {
  const float table[] = {-2, -8, 2, -8, 1, -3, 10, 10};
  const uint32_t ids[] = {0, 1, 3, 1, 1, 2};
  const uint32_t offsets[] = {0, 2, 3, 6};
  const float upstream[] = {3, 1, 20, 30, -2, 1};
  float output[6], gradient[8];
  uint32_t source[6];
  aigpu_emb_summary counts;
  aigpu_emb_shape shape = {
    .rows = 4, .width = 2, .tokens = 6, .bags = 3, .mode = AIGPU_EMB_MAX,
    .flags = AIGPU_EMB_TABLE_GRAD | AIGPU_EMB_PADDING | AIGPU_EMB_SOURCE, .padding = 3
  };
  aigpu_emb_arrays arrays = {
    .table = table, .indices = ids, .offsets = offsets, .upstream = upstream,
    .output = output, .d_table = gradient, .source = source, .summary = &counts
  };
  const uint32_t winners[] = {1, 0, UINT32_MAX, UINT32_MAX, 3, 5};
  const float values[] = {2, -8, 0, 0, 2, -3};
  const float expected[] = {0, 1, 1, 0, 0, 1, 0, 0};
  assert(!aigpu_emb_host(&shape, &arrays, 1));
  assert(!memcmp(winners, source, sizeof(source)));
  assert(!memcmp(expected, gradient, sizeof(gradient)));
  assert(!memcmp(values, output, sizeof(output)));
  assert(counts.empty_bags == 1 && counts.active == 5);
  arrays.source = NULL;
  shape.flags &= ~AIGPU_EMB_SOURCE;
  memset(gradient, 0, sizeof(gradient));
  assert(!aigpu_emb_host(&shape, &arrays, 3));
  assert(!memcmp(expected, gradient, sizeof(gradient)));
}

static void empty(void) {
  const float table[] = {1, 2, 3, 4};
  const uint32_t offsets[] = {0, 0, 0};
  const float upstream[] = {1, -2, 3, 4};
  float output[4], gradient[4];
  aigpu_emb_summary summary;
  aigpu_emb_shape shape = {
    .rows = 2, .width = 2, .bags = 2, .mode = AIGPU_EMB_MEAN,
    .flags = AIGPU_EMB_TABLE_GRAD
  };
  aigpu_emb_arrays arrays = {
    .table = table, .offsets = offsets, .upstream = upstream,
    .output = output, .d_table = gradient, .summary = &summary
  };
  assert(!aigpu_emb_host(&shape, &arrays, 3));
  assert(summary.empty_bags == 2 && !summary.active && !summary.touched && !summary.unique);
  for (int i = 0; i < 4; ++i) {
    assert(output[i] == 0 && gradient[i] == 0);
  }
  shape.mode = AIGPU_EMB_LOOKUP;
  shape.bags = 0;
  arrays.offsets = NULL;
  arrays.output = NULL;
  arrays.upstream = NULL;
  gradient[0] = 12;
  assert(!aigpu_emb_host(&shape, &arrays, 1));
  assert(!gradient[0] && !summary.empty_bags);
  shape.flags |= AIGPU_EMB_SPARSE;
  arrays.d_table = NULL;
  aigpu_emb_sizes sizes;
  assert(!aigpu_emb_requirements(&shape, &sizes));
  assert(!sizes.device_bytes && sizes.staging_bytes == sizeof(summary));
  assert(!aigpu_emb_host(&shape, &arrays, 1));
}

int main(void) {
  weighted();
  maximum();
  empty();
  puts("C17 embedding, max winners and empty requests passed");
  return 0;
}

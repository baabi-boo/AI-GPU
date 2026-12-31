// SPDX-License-Identifier: Apache-2.0
#include "aigpu_flash/attention/native.h"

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

int main(void) {
  _Static_assert(sizeof(aigpu_attn_shape) == 120, "attention shape ABI");
  _Static_assert(sizeof(aigpu_attn_sizes) == 128, "workspace ABI");
  _Static_assert(sizeof(aigpu_attn_sequence) == 16, "sequence ABI");
  _Static_assert(offsetof(aigpu_attn_arrays, output) == 15 * sizeof(void*), "output pointer ABI");
  aigpu_attn_shape shape = {
    .batches = 1, .queries = 2, .keys = 3, .heads = 2, .kv_heads = 1, .width = 1, .values = 1,
    .flags = AIGPU_ATTN_BIAS | AIGPU_ATTN_MASK | AIGPU_ATTN_SLOPES
           | AIGPU_ATTN_LOGSUMEXP | AIGPU_ATTN_ENTROPY,
    .gradients = AIGPU_ATTN_D_QUERY | AIGPU_ATTN_D_KEY | AIGPU_ATTN_D_VALUE
               | AIGPU_ATTN_D_BIAS | AIGPU_ATTN_D_HEADS | AIGPU_ATTN_D_SHARED,
    .left = UINT32_MAX, .right = 0, .bias_axes = AIGPU_ATTN_AXIS_QUERY,
    .mask_axes = AIGPU_ATTN_AXIS_QUERY, .scale = 1
  };
  aigpu_attn_sizes sizes;
  CHECK(aigpu_attn_requirements(NULL, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_attn_requirements(&shape, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_attn_requirements(&shape, &sizes) == AIGPU_FLASH_OK);
  CHECK(sizes.query_elements == 4 && sizes.output_elements == 4);
  CHECK(sizes.key_elements == 3 && sizes.value_elements == 3);
  CHECK(sizes.bias_elements == 6 && sizes.mask_elements == 6 && sizes.metadata_bytes == 4);
  CHECK(sizes.tape_bytes == 4 * (80 + 56) + 2 * 56 && !sizes.split_bytes);
  CHECK(sizes.device_bytes == sizes.tape_bytes + sizes.arena_bytes + sizes.metadata_bytes);
  float q[] = {1, 1, 1, 1};
  float k[] = {0, 0, 0};
  float v[] = {2, 4, 10};
  float y[4], lse[4], entropy[4], dq[4], dk[3], dv[3], db[6], heads[4], shared[2];
  float upstream[] = {11, 2, 11, 3};
  uint8_t mask[] = {0, 0, 0, 1, 1, 1};
  float bias[6] = {0}, slopes[2] = {0};
  aigpu_attn_arrays arrays = {
    .query = q, .key = k, .value = v, .bias = bias, .slopes = slopes,
    .mask = mask, .upstream = upstream, .output = y, .logsumexp = lse, .entropy = entropy,
    .d_query = dq, .d_key = dk, .d_value = dv, .d_bias = db, .d_heads = heads, .d_shared = shared
  };
  CHECK(aigpu_attn_run(NULL, &shape, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_attn_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_attn_host(&shape, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_attn_host(&shape, &arrays, 0) == AIGPU_FLASH_INVALID);
  for (uint32_t pieces = 0; pieces <= shape.keys; ++pieces) {
    shape.partitions = pieces;
    CHECK(aigpu_attn_requirements(&shape, &sizes) == AIGPU_FLASH_OK);
    CHECK(sizes.split_bytes == pieces * 4 * (80 + 8));
    CHECK(aigpu_attn_host(&shape, &arrays, 5) == AIGPU_FLASH_OK);
    for (size_t index = 0; index < 4; ++index) {
      CHECK(y[index] == (index % 2 ? 3 : 0));
      CHECK(lse[index] == (index % 2 ? (float)log(2.) : 0));
      CHECK(entropy[index] == lse[index] && dq[index] == 0);
    }
    CHECK(dk[0] == -2.5f && dk[1] == 2.5f && !dk[2]);
    CHECK(dv[0] == 2.5f && dv[1] == 2.5f && !dv[2]);
    CHECK(!db[0] && !db[1] && !db[2] && db[3] == -2.5f && db[4] == 2.5f && !db[5]);
    CHECK(!heads[0] && heads[1] == 1 && !heads[2] && heads[3] == 1.5f);
    CHECK(!shared[0] && !shared[1]);
  }

  // One visible key on both heads forces a shared-value gradient
  // overflow after a valid forward and zero query derivative.
  mask[4] = 0;
  upstream[1] = upstream[3] = FLT_MAX;
  y[1] = lse[0] = entropy[3] = dq[1] = dk[2] = dv[0] = db[4] = heads[3] = shared[1] = -9;
  CHECK(aigpu_attn_host(&shape, &arrays, 2) == AIGPU_FLASH_NUMERIC);
  CHECK(y[1] == -9 && lse[0] == -9 && entropy[3] == -9 && dq[1] == -9 && dk[2] == -9);
  CHECK(dv[0] == -9 && db[4] == -9 && heads[3] == -9 && shared[1] == -9);
  puts("C17 attention, broadcast gradients, empty masks and late overflow publication passed");
  return 0;
}

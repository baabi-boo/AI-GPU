// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/weights/native.h"

#include <assert.h>
#include <math.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

static void projection(void) {
  const aigpu_weight_shape shape = {2, 3, 3, 3, AIGPU_WEIGHT_SIGNED, 1, 0, 0};
  aigpu_weight_sizes layout;
  assert(aigpu_weight_requirements(&shape, &layout) == AIGPU_FLASH_OK);
  assert(layout.record_bytes == 20 && layout.image_bytes == 104);
  float weight[] = {6, 0, -4, 0, 10, 3};
  const aigpu_weight_pack_args args = {weight, NULL, NULL, 0, 0};
  uint8_t image[104];
  aigpu_weight_statistics stats;
  assert(!aigpu_weight_pack(&shape, &args, image, sizeof(image), &stats));
  assert(stats.overrides == 2 && stats.zeros == 2 && !stats.squared_error);
  assert(!memcmp(image, "AIGPUW01", 8));
  assert(image[64 + 4] == 4 && image[64 + 8] == 36 && image[64 + 9] == 0);
  float output[6];
  assert(!aigpu_weight_unpack(image, sizeof(image), output, 6));
  assert(!memcmp(weight, output, sizeof(output)));
  aigpu_weight_cache_info before;
  assert(!aigpu_weight_cache_host(&before));
  uint64_t token = 0;
  assert(!aigpu_weight_load_host(image, sizeof(image), &token) && token);
  memset(image, 0xa5, sizeof(image));
  uint64_t bad = 83;
  assert(aigpu_weight_load_host(image, sizeof(image), &bad) && bad == 83);
  aigpu_weight_job job = {shape, 2, 14, 15, AIGPU_WEIGHT_ENABLED, AIGPU_WEIGHT_IDENTITY,
                          AIGPU_WEIGHT_F32, AIGPU_WEIGHT_BF16, 1, .5f, -2};
  aigpu_weight_footprint sizes;
  assert(!aigpu_weight_plan(&job, &sizes));
  assert(sizes.resident_bytes == 104 && sizes.result_elements == 4);
  assert(sizes.workspace_bytes == 32 && sizes.staging_bytes == 80);
  float x[] = {1, 2, 3, 1, 2, 3};
  float bias[] = {3, -.5f};
  float gate[] = {2, -1, 1, 1};
  float residual[] = {4, 3, 2, 1};
  float upstream[] = {4, -2, 1, 1};
  uint8_t enabled[] = {1, 0};
  float y[4], dx[6], db[2], dg[4], dr[4];
  aigpu_weight_arrays arrays = {{x, bias, gate, residual}, upstream, enabled, y, {dx, db, dg, dr}};
  for (uint32_t i = 1; i <= 3; ++i) {
    assert(!aigpu_weight_host(token, &job, &arrays, i));
    assert(y[0] == -8 && y[1] == -20 && y[2] == 0 && y[3] == 0);
    assert(db[0] == 8 && db[1] == 2);
    assert(dx[0] == 24 && dx[1] == 10 && dx[2] == -13);
    assert(dx[3] == 0 && dx[4] == 0 && dx[5] == 0);
    assert(dg[0] == 0 && dg[1] == -28 && dg[2] == 0 && dg[3] == 0);
    assert(dr[0] == -8 && dr[1] == 4 && dr[2] == 0 && dr[3] == 0);
  }
  y[0] = 77;
  dx[0] = 87;
  enabled[0] = 2;
  assert(aigpu_weight_host(token, &job, &arrays, 1) == AIGPU_FLASH_INVALID);
  enabled[0] = 1;
  arrays.result = x;
  assert(aigpu_weight_host(token, &job, &arrays, 1) == AIGPU_FLASH_INVALID);
  arrays.result = y;
  job.weight.bits = 4;
  assert(aigpu_weight_host(token, &job, &arrays, 1) == AIGPU_FLASH_INVALID);
  job.weight.bits = 3;
  upstream[0] = NAN;
  assert(aigpu_weight_host(token, &job, &arrays, 1) == AIGPU_FLASH_NUMERIC);
  assert(y[0] == 77 && dx[0] == 87);
  aigpu_weight_cache_info after;
  assert(!aigpu_weight_cache_host(&after));
  assert(after.images == before.images + 1 && after.bytes == before.bytes + sizeof(image));
  assert(after.successful_calls == before.successful_calls + 3);
  assert(after.avoided_bytes == before.avoided_bytes + 2 * sizeof(image));
  assert(!aigpu_weight_release_host(token));
  assert(aigpu_weight_release_host(token) == AIGPU_FLASH_INVALID);
  assert(!aigpu_weight_cache_host(&after));
  assert(after.images == before.images && after.bytes == before.bytes);
}

static void import(void) {
  aigpu_weight_shape shape = {2, 3, 2, 4, AIGPU_WEIGHT_AFFINE, 0, AIGPU_WEIGHT_ORDER, 0};
  uint32_t weight[] = {0x789, 0xf10};
  uint32_t zeros[] = {0x70, 0x56};
  float scales[] = {1, 2, 4, .5f};
  uint32_t index[] = {0, 1, 0};
  aigpu_gptq_arrays args = {weight, zeros, scales, index, 2, 2, 4, 3, AIGPU_GPTQ_ADD_ONE, 0};
  uint8_t image[64 + 24 + 4 * 12];
  assert(!aigpu_weight_gptq(&shape, &args, image, sizeof(image)));
  assert(image[64] == 0 && image[68] == 2 && image[72] == 1);
  float decoded[6];
  float expected[] = {8, 4, 6, -16, -2.5f, 14};
  assert(!aigpu_weight_unpack(image, sizeof(image), decoded, 6));
  assert(!memcmp(decoded, expected, sizeof(expected)));
  uint8_t copy[sizeof(image)];
  memcpy(copy, image, sizeof(copy));
  zeros[1] = 0xff;
  assert(aigpu_weight_gptq(&shape, &args, image, sizeof(image)) == AIGPU_FLASH_INVALID);
  zeros[1] = 0x56;
  index[2] = 1;
  assert(aigpu_weight_gptq(&shape, &args, image, sizeof(image)) == AIGPU_FLASH_INVALID);
  index[2] = 0;
  weight[1] |= 1U << 12;
  assert(aigpu_weight_gptq(&shape, &args, image, sizeof(image)) == AIGPU_FLASH_INVALID);
  assert(!memcmp(copy, image, sizeof(copy)));
}

int main(void) {
  projection();
  import();
  puts("C17 grouped packing, immutable cache, mixed projection and GPTQ validation passed");
  return 0;
}

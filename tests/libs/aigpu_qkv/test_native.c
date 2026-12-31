// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/qkv/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static void transpose(void) {
  const float x[] = {1, 2, 3, 4, 5, 6, 7, 10, 20, 30, 40, 50, 60, 70};
  const float bias[7] = {0};
  const float table[] = {0, 1, 1, 0};
  const float dq[] = {1, 2, 3, 4, 5, 6, 7, 8};
  const float dk[] = {9, 10, 11, 12};
  const float dv[] = {13, 14};
  float q[8], k[4], v[2], dx[14], db[7], dr[4];
  aigpu_qkv_shape shape = {
    .batches = 1, .tokens = 2, .heads = 2, .kv_heads = 1, .width = 2, .values = 1,
    .flags = AIGPU_QKV_BIAS, .gradients = AIGPU_QKV_D_INPUT | AIGPU_QKV_D_ROTARY | AIGPU_QKV_D_BIAS,
    .positions = 2, .first_position = UINT32_MAX - 1, .rotary_features = 2
  };
  aigpu_qkv_arrays a = {
    .input = x, .bias = bias, .rotary = table, .g_query = dq, .g_key = dk, .g_value = dv,
    .query = q, .key = k, .value = v, .d_input = dx, .d_bias = db, .d_rotary = dr
  };
  aigpu_qkv_sizes sizes;
  assert(!aigpu_qkv_requirements(&shape, &sizes));
  assert(sizes.channels == 7 && sizes.input == 14 && sizes.token_count == 2);
  assert(sizes.query == 8 && sizes.key == 4 && sizes.value == 2 && sizes.rotary == 4);
  assert(!sizes.query_parameters && !sizes.key_parameters);
  assert(sizes.workspace_bytes == 20 && sizes.planning_bytes == 36);
  assert(sizes.staging_bytes == 4 * (8 + 4 + 2 + 14 + 7 + 4));
  assert(sizes.device_bytes == sizes.workspace_bytes + sizes.staging_bytes + 4 * (14 + 7 + 4 + 14));
  assert(!aigpu_qkv_host(&shape, &a, 7));
  const float want_q[] = {-2, 1, 10, 20, -4, 3, 30, 40};
  const float want_k[] = {-6, 5, 50, 60};
  const float want_dx[] = {2, -1, 6, -5, 10, -9, 13, 3, 4, 7, 8, 11, 12, 14};
  const float want_db[] = {5, 3, 13, 3, 21, 3, 27};
  const float want_dr[] = {149, -6, 1910, -120};
  assert(!memcmp(q, want_q, sizeof(q)) && !memcmp(k, want_k, sizeof(k)));
  assert(v[0] == 7 && v[1] == 70);
  assert(!memcmp(dx, want_dx, sizeof(dx)) && !memcmp(db, want_db, sizeof(db)));
  assert(!memcmp(dr, want_dr, sizeof(dr)));

  q[0] = 111;
  a.d_input = q + 1;
  assert(aigpu_qkv_host(&shape, &a, 1) == AIGPU_FLASH_INVALID);
  a.d_input = dx;
  a.g_query = NULL;
  assert(aigpu_qkv_host(&shape, &a, 1) != 0);
  a.g_query = dq;
  assert(aigpu_qkv_host(&shape, &a, 0) == AIGPU_FLASH_INVALID);
  assert(aigpu_qkv_host(NULL, &a, 2) == AIGPU_FLASH_INVALID);
  assert(aigpu_qkv_host(&shape, NULL, 2) == AIGPU_FLASH_INVALID);
  assert(aigpu_qkv_run(NULL, &shape, &a) != 0);
  assert(aigpu_qkv_requirements(&shape, NULL) != 0 && aigpu_qkv_requirements(NULL, &sizes) != 0);
  shape.first_position = UINT32_MAX;
  aigpu_qkv_sizes saved = sizes;
  assert(aigpu_qkv_requirements(&shape, &sizes) != 0);
  assert(!memcmp(&saved, &sizes, sizeof(saved)));
  assert(q[0] == 111);
}

static void cancellation(void) {
  const float big = 0x1p100f;
  const float x[] = {big, big, big};
  const float residual[] = {1, -2, 3};
  const float bias[] = {-big, -big, -big};
  float q, k, v;
  aigpu_qkv_shape shape = {
    .batches = 1, .tokens = 1, .heads = 1, .kv_heads = 1, .width = 1, .values = 1,
    .flags = AIGPU_QKV_RESIDUAL | AIGPU_QKV_BIAS, .beta = 1
  };
  aigpu_qkv_arrays a = {
    .input = x, .residual = residual, .bias = bias, .query = &q, .key = &k, .value = &v
  };
  assert(!aigpu_qkv_host(&shape, &a, UINT32_MAX));
  assert(q == 1 && k == -2 && v == 3);
  shape.beta = FLT_MAX;
  assert(aigpu_qkv_host(&shape, &a, 3) == AIGPU_FLASH_NUMERIC);
  assert(q == 1 && k == -2 && v == 3);
  shape.beta = 1;
  shape.normalization = AIGPU_QKV_LAYER;
  shape.epsilon = 1e-6f;
  float upstream = 2;
  float da[3];
  a.g_query = a.g_key = a.g_value = &upstream;
  a.d_residual = da;
  shape.gradients = AIGPU_QKV_D_RESIDUAL;
  assert(!aigpu_qkv_host(&shape, &a, 2));
  assert(q == 0 && k == 0 && v == 3);
  assert(!da[0] && !da[1] && da[2] == 2);
}

static void disabled_suffix(void) {
  const float x[] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10};
  const float table[] = {0, 1};
  uint8_t mask[] = {1, 0};
  float q[4], k[4], v[2];
  aigpu_qkv_shape s = {
    .batches = 1, .tokens = 2, .heads = 1, .kv_heads = 1, .width = 2, .values = 1,
    .flags = AIGPU_QKV_ENABLED, .first_position = UINT32_MAX, .positions = 1, .rotary_features = 2
  };
  aigpu_qkv_arrays a = {
    .input = x, .rotary = table, .enabled = mask, .query = q, .key = k, .value = v
  };
  aigpu_qkv_sizes sizes;
  assert(!aigpu_qkv_requirements(&s, &sizes));
  assert(!aigpu_qkv_host(&s, &a, 3));
  assert(q[0] == -2 && q[1] == 1 && k[0] == -4 && k[1] == 3 && v[0] == 5);
  assert(!q[2] && !q[3] && !k[2] && !k[3] && !v[1]);
  mask[1] = 1;
  q[0] = 17;
  k[3] = -18;
  v[1] = 19;
  assert(aigpu_qkv_host(&s, &a, 3) != 0);
  assert(q[0] == 17 && k[3] == -18 && v[1] == 19);
  s.flags = 0;
  assert(aigpu_qkv_requirements(&s, &sizes) != 0);
}

int main(void) {
  disabled_suffix();
  transpose();
  cancellation();
  puts("C17 QKV split, fused residual and rotary transpose passed");
  return 0;
}

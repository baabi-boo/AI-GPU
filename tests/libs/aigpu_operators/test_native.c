// SPDX-License-Identifier: Apache-2.0
#include "aigpu_blas/operators/native.h"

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
  _Static_assert(sizeof(aigpu_op_shape) == 80, "operator shape ABI");
  _Static_assert(sizeof(aigpu_op_sizes) == 128, "allocation sizes ABI");
  _Static_assert(offsetof(aigpu_op_arrays, result) == 12 * sizeof(void*), "output pointer ABI");
  aigpu_op_shape shape = {
    .operation = AIGPU_OP_LINEAR, .rows = 2, .depth = 2, .cols = 2, .alpha = 1,
    .gradients = (1u << AIGPU_ARG_X) | (1u << AIGPU_ARG_WEIGHT) | (1u << AIGPU_ARG_BIAS),
    .optional = 1u << AIGPU_ARG_BIAS
  };
  aigpu_op_sizes sizes;
  CHECK(aigpu_op_requirements(NULL, &sizes) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_requirements(&shape, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_requirements(&shape, &sizes) == AIGPU_FLASH_OK);
  CHECK(sizes.result_elements == 4 && sizes.elements[AIGPU_ARG_BIAS] == 2);
  CHECK(sizes.external_bytes == 456 && sizes.temporary_bytes == 200);
  CHECK(!sizes.record_bytes && sizes.device_bytes == 656);

  float x[] = {1, 2, 3, 4};
  float w[] = {2, 1, 3, -1};
  float bias[] = {4, 2};
  float incoming[] = {1, -1, 2, 3};
  float y[4], dx[4], dw[4], db[2];
  aigpu_op_arrays arrays = {
    .inputs = {[AIGPU_ARG_X] = x, [AIGPU_ARG_WEIGHT] = w, [AIGPU_ARG_BIAS] = bias},
    .upstream = incoming, .result = y,
    .derivatives = {[AIGPU_ARG_X] = dx, [AIGPU_ARG_WEIGHT] = dw, [AIGPU_ARG_BIAS] = db}
  };
  CHECK(aigpu_op_run(NULL, &shape, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_host(&shape, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_host(&shape, &arrays, 0) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_op_host(&shape, &arrays, 3) == AIGPU_FLASH_OK);
  CHECK(!memcmp(y, (float[]){8, 3, 14, 7}, sizeof(y)));
  CHECK(!memcmp(dx, (float[]){-1, 2, 13, -1}, sizeof(dx)));
  CHECK(!memcmp(dw, (float[]){7, 10, 8, 10}, sizeof(dw)));
  CHECK(!memcmp(db, (float[]){3, 2}, sizeof(db)));
  incoming[2] = 2e38f;
  y[1] = dx[3] = dw[2] = db[0] = -47;
  CHECK(aigpu_op_host(&shape, &arrays, 2) == AIGPU_FLASH_NUMERIC);
  CHECK(y[1] == -47 && dx[3] == -47 && dw[2] == -47 && db[0] == -47);
  puts("C17 operator ABI, linear pullback and late overflow publication passed");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_moe/training/native.h"

#include <math.h>
#include <stddef.h>
#include <stdio.h>

#define CHECK(test) do { \
  if (!(test)) { \
    fprintf(stderr, "%s:%d: %s (%s)\n", __FILE__, __LINE__, #test, aigpu_flash_error()); \
    return 1; \
  } \
} while (0)

int main(void) {
  _Static_assert(sizeof(aigpu_moe_training) == 16, "options ABI");
  _Static_assert(sizeof(aigpu_moe_training_sizes) == 160, "sizes ABI");
  _Static_assert(offsetof(aigpu_moe_derivatives, d_residual) == 9 * sizeof(void*), "gradient ABI");
  aigpu_moe_shape shape = {
    .tokens = 1, .experts = 1, .top = 1, .input_width = 1, .hidden_width = 1, .output_width = 1,
    .groups = 1, .selected_groups = 1, .alignment = 1, .scale = 1,
    .activation = AIGPU_MOE_RELU, .flags = AIGPU_MOE_RESIDUAL
  };
  aigpu_moe_training train = {
    .leaves = AIGPU_MOE_D_INPUT | AIGPU_MOE_D_LOGITS | AIGPU_MOE_D_DOWN, .tied = 1,
    .balance = .1f, .z_loss = .25f
  };
  aigpu_moe_training_sizes memory;
  CHECK(aigpu_moe_train_requirements(NULL, &train, &memory) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_requirements(&shape, NULL, &memory) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_requirements(&shape, &train, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_requirements(&shape, &train, &memory) == AIGPU_FLASH_OK);
  CHECK(memory.gradient_bytes == 196 && memory.device_bytes == 196 + memory.forward.device_bytes);
  float x = 3, score = 2, gate = 2, up = 1, down = 4;
  float y = 9, weight = 7, upstream = 2, dx = 4, ds = 5, dd = 6;
  aigpu_moe_arrays arrays = {
    .input = &x, .logits = &score, .gate = &gate, .up = &up, .down = &down, .residual = &x,
    .y = &y, .weights = &weight
  };
  aigpu_moe_derivatives derivatives = {
    .upstream = &upstream, .d_input = &dx, .d_logits = &ds, .d_down = &dd
  };
  CHECK(aigpu_moe_train(NULL, &shape, &arrays, &train, &derivatives) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_host(&shape, &arrays, NULL, &derivatives, 2) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_host(&shape, NULL, &train, &derivatives, 2) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_host(&shape, &arrays, &train, NULL, 2) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_train_host(&shape, &arrays, &train, &derivatives, 0) == AIGPU_FLASH_INVALID);
  upstream = 1e38f;
  CHECK(aigpu_moe_train_host(&shape, &arrays, &train, &derivatives, 1) == AIGPU_FLASH_NUMERIC);
  CHECK(y == 9 && weight == 7 && dx == 4 && ds == 5 && dd == 6);
  upstream = 2;
  CHECK(aigpu_moe_train_host(&shape, &arrays, &train, &derivatives, 3) == AIGPU_FLASH_OK);
  CHECK(y == 75 && weight == 1 && dx == 98 && ds == 1 && dd == 36);
  puts("C17 tied expert gradients and late failure publication passed");
  return 0;
}

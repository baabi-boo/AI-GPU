// SPDX-License-Identifier: Apache-2.0
#include "aigpu_moe/experts/native.h"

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
  _Static_assert(sizeof(aigpu_moe_shape) == 72, "shape ABI");
  _Static_assert(sizeof(aigpu_moe_sizes) == 144, "sizes ABI");
  _Static_assert(offsetof(aigpu_moe_arrays, y) == 11 * sizeof(void*), "result ABI");
  aigpu_moe_shape shape = {
    .tokens = 3, .experts = 2, .top = 2, .input_width = 1, .hidden_width = 1, .output_width = 1,
    .groups = 1, .selected_groups = 1, .capacity = 1, .alignment = 2, .scale = 1,
    .activation = AIGPU_MOE_RELU, .normalize = AIGPU_MOE_SELECTED,
    .flags = AIGPU_MOE_MASK | AIGPU_MOE_RESIDUAL | AIGPU_MOE_BIASES
  };
  aigpu_moe_sizes size;
  CHECK(aigpu_moe_requirements(NULL, &size) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_requirements(&shape, NULL) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_requirements(&shape, &size) == AIGPU_FLASH_OK);
  CHECK(size.input_elements == 3 && size.logits_elements == 6 && !size.correction_elements);
  CHECK(size.gate_elements == 2 && size.up_elements == 2 && size.down_elements == 2);
  CHECK(size.gate_bias_elements == 2 && size.up_bias_elements == 2 && size.down_bias_elements == 2);
  CHECK(size.enabled_bytes == 3 && size.packed_rows == 4 && size.assignments == 6);
  CHECK(size.output_elements == 3 && size.residual_elements == 3);
  CHECK(size.workspace_bytes == 16 && size.routing_bytes > 100);
  CHECK(size.device_bytes == size.arena_bytes + size.routing_bytes + size.workspace_bytes + 3);
  shape.groups = 0;
  CHECK(aigpu_moe_requirements(&shape, &size) == AIGPU_FLASH_INVALID);
  CHECK(size.output_elements == 3 && size.residual_elements == 3);
  shape.groups = 1;
  float x[3] = {2, -4, 1};
  float logits[6] = {0};
  float gate[2] = {2, 3};
  float up[2] = {1, 1};
  float down[2] = {2, 4};
  float bias[2] = {0};
  float residual[3] = {1, 2, 3};
  uint8_t enabled[3] = {1, 0, 1};
  float y[3] = {0};
  uint32_t indices[6] = {0};
  float weights[6] = {0};
  uint32_t counts[2] = {0};
  aigpu_moe_arrays arrays = {
    x, logits, NULL, gate, up, down, bias, bias, bias, residual,
    enabled, y, indices, weights, counts
  };
  CHECK(aigpu_moe_run(NULL, &shape, &arrays) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_host(&shape, &arrays, 0) != AIGPU_FLASH_OK);
  CHECK(aigpu_moe_host(NULL, &arrays, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_host(&shape, NULL, 1) == AIGPU_FLASH_INVALID);
  CHECK(aigpu_moe_host(&shape, &arrays, 2) == AIGPU_FLASH_OK);
  CHECK(y[0] == 33 && y[1] == 2 && y[2] == 3);
  CHECK(indices[0] == 0 && indices[1] == 1 && indices[4] == 0 && indices[5] == 1);
  CHECK(indices[2] == UINT32_MAX && indices[3] == UINT32_MAX);
  CHECK(counts[0] == 1 && counts[1] == 1);
  CHECK(weights[0] == .5f && weights[1] == .5f && !weights[4] && !weights[5]);
  y[0] = -7;
  counts[1] = UINT32_MAX;
  indices[0] = 123;
  weights[5] = 7;
  arrays.y = x;
  CHECK(aigpu_moe_host(&shape, &arrays, 3) != AIGPU_FLASH_OK && x[0] == 2);
  arrays.y = y;
  arrays.weights = y;
  CHECK(aigpu_moe_host(&shape, &arrays, 3) != AIGPU_FLASH_OK);
  arrays.weights = weights;
  arrays.enabled = NULL;
  CHECK(aigpu_moe_host(&shape, &arrays, 3) != AIGPU_FLASH_OK);
  arrays.enabled = enabled;
  x[1] = NAN;
  CHECK(aigpu_moe_host(&shape, &arrays, 3) == AIGPU_FLASH_NUMERIC);
  CHECK(strlen(aigpu_flash_error()) != 0);
  x[1] = 0;
  enabled[2] = 3;
  CHECK(aigpu_moe_host(&shape, &arrays, 3) != AIGPU_FLASH_OK);
  CHECK(y[0] == -7 && counts[1] == UINT32_MAX && indices[0] == 123 && weights[5] == 7);
  enabled[2] = 1;
  arrays.weights = NULL;
  arrays.indices = NULL;
  arrays.counts = NULL;
  CHECK(aigpu_moe_host(&shape, &arrays, 13) == AIGPU_FLASH_OK && y[0] == 33);
  puts("C17 expert execution and publication passed");
  return 0;
}

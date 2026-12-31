// SPDX-License-Identifier: Apache-2.0
#include "aigpu_flash/native.h"

#include <stddef.h>

_Static_assert(sizeof(aigpu_flash_shape) == 52, "shape layout");
_Static_assert(offsetof(aigpu_flash_shape, scale) == 44, "scale field");
_Static_assert(offsetof(aigpu_flash_shape, cap) == 48, "cap field");
_Static_assert(sizeof(aigpu_flash_sizes) == 72, "size layout");
_Static_assert(offsetof(aigpu_flash_sizes, device_bytes) == 64, "total field");

int main(void) {
  aigpu_flash_shape shape = {
      .queries = 3,
      .keys = 5,
      .heads = 8,
      .kv_heads = 2,
      .width = 19,
      .values = 17,
      .page_size = 4,
      .page_count = 7,
      .first_offset = 2,
      .partitions = 2,
      .scale = 1.0f,
  };
  aigpu_flash_sizes sizes = {0};
  if (aigpu_flash_requirements(&shape, &sizes) != AIGPU_FLASH_OK) {
    return 1;
  }
  if (sizes.q_elements != 456 || sizes.k_elements != 1064 || sizes.v_elements != 952
      || sizes.y_elements != 408 || sizes.page_ids != 2 || !sizes.workspace_bytes
      || sizes.device_bytes != sizes.arena_bytes + sizes.workspace_bytes + sizes.metadata_bytes) {
    return 2;
  }
  shape.partitions = 6;
  if (aigpu_flash_requirements(&shape, &sizes) != AIGPU_FLASH_INVALID
      || !*aigpu_flash_error()) {
    return 3;
  }
  if (aigpu_flash_open(NULL, 0, NULL) != AIGPU_FLASH_INVALID
      || aigpu_flash_run(NULL, &shape, NULL, NULL, NULL, NULL, NULL) != AIGPU_FLASH_INVALID
      || aigpu_flash_close(NULL) != AIGPU_FLASH_INVALID) {
    return 4;
  }
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "aigpu_flash/latent/native.h"

#include <stddef.h>

_Static_assert(sizeof(aigpu_mla_shape) == 60, "latent ABI shape");
_Static_assert(offsetof(aigpu_mla_shape, rank) == 28, "rank offset");
_Static_assert(offsetof(aigpu_mla_shape, scale) == 52, "scale offset");
_Static_assert(sizeof(aigpu_mla_sizes) == 80, "latent ABI sizes");

int main(void) {
  aigpu_mla_shape shape = {
      .queries = 3,
      .keys = 7,
      .heads = 6,
      .kv_heads = 2,
      .content = 7,
      .rotary = 8,
      .values = 5,
      .rank = 12,
      .page_size = 4,
      .page_count = 8,
      .first_offset = 2,
      .partitions = 3,
      .scale = 0.25f,
  };
  aigpu_mla_sizes sizes = {0};
  if (aigpu_mla_requirements(&shape, &sizes) != AIGPU_FLASH_OK) {
    return 1;
  }
  if (sizes.q_elements != 270 || sizes.latent_elements != 384 || sizes.pe_elements != 256
      || sizes.projection_elements != 288 || sizes.y_elements != 90 || sizes.page_ids != 3) {
    return 2;
  }
  if (!sizes.workspace_bytes || !sizes.metadata_bytes || !sizes.arena_bytes
      || sizes.device_bytes != sizes.arena_bytes + sizes.workspace_bytes + sizes.metadata_bytes) {
    return 3;
  }
  shape.rank = UINT32_MAX;
  if (aigpu_mla_requirements(&shape, &sizes) != AIGPU_FLASH_NUMERIC || !*aigpu_flash_error()) {
    return 4;
  }
  if (aigpu_mla_requirements(NULL, &sizes) != AIGPU_FLASH_INVALID
      || aigpu_mla_requirements(&shape, NULL) != AIGPU_FLASH_INVALID
      || aigpu_mla_run(NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL) != AIGPU_FLASH_INVALID) {
    return 5;
  }
  return 0;
}

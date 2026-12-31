// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <stdint.h>

struct Affine {
  uint64_t source;
  uint64_t destination;
  uint32_t width;
  uint32_t rows;
  uint32_t slices;
  uint32_t scale;
  uint32_t bias;
  uint32_t reserved;
};

static_assert(sizeof(Affine) == 40);

// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../checkpoint/internal.h"
#include <aigpu/checkpoint.h>

int ag_pack_page(const void *page, size_t bytes, struct drm_aigpu_block *out) {
  if (!page || !out || bytes != DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  return ag_encode_block(page, out);
}

static bool ag_uniform(const __u8 *line) {
  __u32 i;

  for (i = DRM_AIGPU_IMAGE_WORD_BYTES; i < DRM_AIGPU_IMAGE_LINE_BYTES;
       i += DRM_AIGPU_IMAGE_WORD_BYTES) {
    if (memcmp(line, line + i, DRM_AIGPU_IMAGE_WORD_BYTES)) {
      return false;
    }
  }
  return true;
}

/* A canonical representation makes byte-wise equality equivalent to
 * equality of expanded pages. Reject overlong encodings and nonzero
 * tails before allowing any writes into the destination. */
int ag_check_block(const struct drm_aigpu_block *block) {
  static const __u8 zeros[DRM_AIGPU_PAGE_BYTES] = {0};
  __u32 i, consumed = 0;

  if (!block) {
    return -EINVAL;
  }
  if (block->reserved || !ag_encoding_size(block->bytes) || (block->literal & block->repeated)) {
    return -EBADMSG;
  }
  for (i = 0; i < DRM_AIGPU_IMAGE_LINES; ++i) {
    __u64 bit = 1ULL << i;
    const __u8 *line = block->data + consumed;

    if (block->literal & bit) {
      if (block->bytes - consumed < DRM_AIGPU_IMAGE_LINE_BYTES || ag_uniform(line)) {
        return -EBADMSG;
      }
      consumed += DRM_AIGPU_IMAGE_LINE_BYTES;
    } else if (block->repeated & bit) {
      if (block->bytes - consumed < DRM_AIGPU_IMAGE_WORD_BYTES
          || !memcmp(zeros, line, DRM_AIGPU_IMAGE_WORD_BYTES)) {
        return -EBADMSG;
      }
      consumed += DRM_AIGPU_IMAGE_WORD_BYTES;
    }
  }
  if (consumed != block->bytes || memcmp(block->data + consumed, zeros, sizeof(zeros) - consumed)) {
    return -EBADMSG;
  }
  return 0;
}

int ag_unpack_page(const struct drm_aigpu_block *block, void *page, size_t bytes) {
  __u8 *output = page;
  __u32 i, position = 0;
  int rc;

  if (!output || bytes != DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  rc = ag_check_block(block);
  if (rc) {
    return rc;
  }
  for (i = 0; i < DRM_AIGPU_IMAGE_LINES; ++i) {
    __u64 bit = 1ULL << i;

    if (block->literal & bit) {
      memcpy(output, block->data + position, DRM_AIGPU_IMAGE_LINE_BYTES);
      position += DRM_AIGPU_IMAGE_LINE_BYTES;
    } else if (block->repeated & bit) {
      __u32 j;

      for (j = 0; j < DRM_AIGPU_IMAGE_LINE_BYTES; j += DRM_AIGPU_IMAGE_WORD_BYTES) {
        memcpy(output + j, block->data + position, DRM_AIGPU_IMAGE_WORD_BYTES);
      }
      position += DRM_AIGPU_IMAGE_WORD_BYTES;
    } else {
      memset(output, 0, DRM_AIGPU_IMAGE_LINE_BYTES);
    }
    output += DRM_AIGPU_IMAGE_LINE_BYTES;
  }
  return 0;
}

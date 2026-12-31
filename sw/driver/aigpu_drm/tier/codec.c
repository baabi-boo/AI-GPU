// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

#define AG_CACHE_LINE 64U
#define AG_CACHE_WORD 4U

#if DRM_AIGPU_PAGE_BYTES != AG_CACHE_LINE * 64
#error "The private line masks require exactly 64 cache lines"
#endif

static bool ag_repeated_line(const __u8 *data) {
  __u32 offset;

  for (offset = AG_CACHE_WORD; offset < AG_CACHE_LINE; offset += AG_CACHE_WORD) {
    if (memcmp(data, data + offset, AG_CACHE_WORD)) {
      return false;
    }
  }
  return true;
}

static __u32 ag_payload_bytes(__u64 literal, __u64 repeated) {
  return ag_count_bits(literal) * AG_CACHE_LINE + ag_count_bits(repeated) * AG_CACHE_WORD;
}

bool ag_snapshot_valid(const struct ag_saved *saved) {
  return !(saved->literal & saved->repeated)
      && saved->bytes == ag_payload_bytes(saved->literal, saved->repeated);
}

/* The private backing has one exact-length allocation, even for a zero
 * page. No architecture-specific word alignment or floating-point loads. */
int ag_snapshot_encode(const __u8 *page, struct ag_saved **out) {
  static const __u8 zero[AG_CACHE_WORD] = {0};
  struct ag_saved *saved;
  __u64 repeated = 0;
  __u64 literal = 0;
  __u32 position = 0;
  __u32 length, line;

  for (line = 0; line < 64; ++line) {
    const __u8 *data = page + line * AG_CACHE_LINE;

    if (!ag_repeated_line(data)) {
      literal |= 1ULL << line;
    } else if (memcmp(data, zero, AG_CACHE_WORD)) {
      repeated |= 1ULL << line;
    }
  }
  length = ag_payload_bytes(literal, repeated);
  saved = ag_zeroed(sizeof(*saved) + length);
  if (!saved) {
    return -ENOMEM;
  }
  saved->literal = literal;
  saved->repeated = repeated;
  saved->bytes = length;
  for (line = 0; line < 64; ++line) {
    __u64 bit = 1ULL << line;

    if ((literal | repeated) & bit) {
      __u32 bytes = (literal & bit) ? AG_CACHE_LINE : AG_CACHE_WORD;

      memcpy(saved->data + position, page + line * AG_CACHE_LINE, bytes);
      position += bytes;
    }
  }
  *out = saved;
  return 0;
}

int ag_snapshot_decode(const struct ag_saved *saved, __u8 *destination) {
  __u32 line, position = 0;

  if (!ag_snapshot_valid(saved)) {
    return -EUCLEAN;
  }
  for (line = 0; line < 64; ++line) {
    __u8 *data = destination + line * AG_CACHE_LINE;
    __u64 bit = 1ULL << line;

    if (saved->literal & bit) {
      memcpy(data, saved->data + position, AG_CACHE_LINE);
      position += AG_CACHE_LINE;
    } else if (saved->repeated & bit) {
      __u32 offset;

      for (offset = 0; offset < AG_CACHE_LINE; offset += AG_CACHE_WORD) {
        memcpy(data + offset, saved->data + position, AG_CACHE_WORD);
      }
      position += AG_CACHE_WORD;
    } else {
      memset(data, 0, AG_CACHE_LINE);
    }
  }
  return 0;
}

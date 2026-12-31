// SPDX-License-Identifier: Apache-2.0
#include "memory_fixture.h"
#include <aigpu/checkpoint.h>

static unsigned int draw(void) {
  static __u32 seed = 329;

  seed ^= seed << 13;
  seed ^= seed >> 17;
  seed ^= seed << 5;
  return seed;
}

static void all_lines(void) {
  struct drm_aigpu_block block;
  __u8 input[PAGE];
  __u8 packed[PAGE];
  __u8 output[PAGE];
  unsigned int trial;

  for (trial = 0; trial < 512; ++trial) {
    __u64 literal = 0;
    __u64 repeated = 0;
    unsigned int i, j, bytes = 0;

    memset(packed, 0, sizeof(packed));
    for (i = 0; i < 64; ++i) {
      __u8 *line = input + 64 * i;
      unsigned int type = trial < 3 ? trial : draw() % 3;

      if (!type) {
        memset(line, 0, 64);
      } else if (type == 1) {
        __u32 value = draw() | 1;

        for (j = 0; j < 64; j += 4) {
          memcpy(line + j, &value, sizeof(value));
        }
        memcpy(packed + bytes, line, 4);
        bytes += 4;
        repeated |= 1ULL << i;
      } else {
        for (j = 0; j < 64; ++j) {
          line[j] = draw();
        }
        line[4] = line[0] ^ 1;
        memcpy(packed + bytes, line, 64);
        bytes += 64;
        literal |= 1ULL << i;
      }
    }
    memset(&block, 0x57, sizeof(block));
    CHECK(!ag_pack_page(input, PAGE, &block));
    CHECK(block.literal == literal && block.repeated == repeated);
    CHECK(block.bytes == bytes && !block.reserved);
    CHECK(!memcmp(packed, block.data, PAGE));
    CHECK(!ag_check_block(&block));
    memset(output, 0x5a, sizeof(output));
    CHECK(!ag_unpack_page(&block, output, PAGE));
    CHECK(!memcmp(input, output, PAGE));
  }
}

static void bad(const struct drm_aigpu_block *block) {
  __u8 sentinel[PAGE], output[PAGE];

  memset(sentinel, 0x37, PAGE);
  memcpy(output, sentinel, PAGE);
  CHECK(ag_check_block(block) == -EBADMSG);
  CHECK(ag_unpack_page(block, output, PAGE) == -EBADMSG);
  CHECK(!memcmp(output, sentinel, PAGE));
}

static void reject(void) {
  struct drm_aigpu_block block = {0};
  __u8 output[PAGE] = {0};
  unsigned int i;

  CHECK(!ag_check_block(&block));
  CHECK(ag_check_block(NULL) == -EINVAL);
  CHECK(ag_pack_page(NULL, PAGE, &block) == -EINVAL);
  CHECK(ag_pack_page(output, 0, &block) == -EINVAL);
  CHECK(ag_pack_page(output, PAGE, NULL) == -EINVAL);
  CHECK(ag_unpack_page(NULL, output, PAGE) == -EINVAL);
  CHECK(ag_unpack_page(&block, NULL, PAGE) == -EINVAL);
  CHECK(ag_unpack_page(&block, output, PAGE - 1) == -EINVAL);
  block.reserved = 1;
  bad(&block);
  block.reserved = 0;
  block.data[PAGE - 1] = 1;
  bad(&block);
  block.data[PAGE - 1] = 0;
  for (i = 0; i < 64; ++i) {
    block.literal = block.repeated = 1ULL << i;
    block.bytes = 68;
    bad(&block);
    block.literal = 0;
    block.bytes = 4;
    bad(&block);
    block.repeated = 0;
    block.literal = 1ULL << i;
    block.bytes = 64;
    bad(&block);
    memset(block.data, 3, 64);
    bad(&block);
    block.data[63] = 2;
    CHECK(!ag_check_block(&block));
    block.bytes = 60;
    bad(&block);
    block.bytes = 68;
    bad(&block);
    memset(block.data, 0, 64);
  }
  block.bytes = UINT32_MAX;
  bad(&block);
  block.bytes = PAGE - 4;
  bad(&block);
  block.bytes = 0;
  bad(&block);
}

int main(void) {
  all_lines();
  reject();
  return pass("canonical page checkpoint block coding");
}

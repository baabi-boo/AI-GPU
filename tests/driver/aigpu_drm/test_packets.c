// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"
#include <aigpu/queue.h>

static void wire_encoding(void) {
  const struct ag_instruction ops[] = {
    {0x700001456321ULL, 0xabcdef1234ULL, 0x3ffffU, DRM_AIGPU_CMD_COPY},
    {3, 0, 0, DRM_AIGPU_CMD_FENCE},
    {0x1000, 0x80ff061234567890ULL, 0, DRM_AIGPU_CMD_SIGNAL},
    {DRM_AIGPU_VA_END - 8, UINT64_MAX, 3, DRM_AIGPU_CMD_WAIT},
  };
  const __u8 payload[][28] = {
    {3, 0, 0, 0, 0x21, 0x63, 0x45, 1, 0, 0x70, 0, 0,
     0x34, 0x12, 0xef, 0xcd, 0xab, 0, 0, 0, 0xff, 0xff, 3},
    {7, 0, 0, 0, 3},
    {8, 0, 0, 0, 0, 0x10, 0, 0, 0, 0, 0, 0,
     0x90, 0x78, 0x56, 0x34, 0x12, 6, 0xff, 0x80},
    {9, 0, 0, 0, 0xf8, 0xff, 0xff, 0xff, 0xff, 0x7f, 0, 0,
     0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 3},
  };
  const int sizes[] = {28, 8, 20, 28};
  unsigned int i;

  for (i = 0; i < 4; ++i) {
    unsigned int offset;

    CHECK(ag_packet_size(&ops[i]) == sizes[i]);
    for (offset = 0; offset <= 68; ++offset) {
      struct drm_aigpu_line encoded = {0};
      struct drm_aigpu_line golden = {0};
      struct ag_instruction out = {0};
      int rc = ag_packet_write(&encoded, offset, &ops[i]);

      if (offset > 64 || offset % 4) {
        CHECK(rc == -EINVAL);
        CHECK(ag_packet_read(&encoded, offset, &out) == -EINVAL);
      } else if (offset + sizes[i] > 64) {
        CHECK(rc == -EMSGSIZE);
        if (offset < 64) {
          golden.bytes[offset] = ops[i].opcode;
          CHECK(ag_packet_read(&golden, offset, &out) == -EMSGSIZE);
          golden.bytes[offset] = 0;
        }
      } else {
        CHECK(rc == sizes[i]);
        memcpy(golden.bytes + offset, payload[i], sizes[i]);
        CHECK(ag_packet_write(&encoded, offset, &ops[i]) == -EEXIST);
        CHECK(ag_packet_read(&golden, offset, &out) == sizes[i]);
        CHECK(out.opcode == ops[i].opcode && out.arg0 == ops[i].arg0);
        CHECK(out.arg1 == ops[i].arg1 && out.arg2 == ops[i].arg2);
        CHECK(!ag_packet_read(&golden, offset + sizes[i], &out));
      }
      CHECK(!memcmp(&encoded, &golden, sizeof(encoded)));
    }
  }
}

static void rejected(void) {
  const struct ag_instruction invalid[] = {
    {4095, 4096, 1, DRM_AIGPU_CMD_COPY},
    {4096, 4096, 0, DRM_AIGPU_CMD_COPY},
    {4096, DRM_AIGPU_VA_END - 1, 2, DRM_AIGPU_CMD_COPY},
    {4096, 4096, UINT64_MAX, DRM_AIGPU_CMD_COPY},
    {1, 1, 0, DRM_AIGPU_CMD_FENCE},
    {0, 0, 0, DRM_AIGPU_CMD_FENCE},
    {4, 0, 0, DRM_AIGPU_CMD_FENCE},
    {0x1001, 9, 0, DRM_AIGPU_CMD_SIGNAL},
    {0x1000, 9, 1, DRM_AIGPU_CMD_SIGNAL},
    {DRM_AIGPU_VA_END, 0, 0, DRM_AIGPU_CMD_WAIT},
    {0x1000, 9, 4, DRM_AIGPU_CMD_WAIT},
  };
  struct ag_instruction out = {4096, 4096, DRM_AIGPU_COPY_MAX + 1, DRM_AIGPU_CMD_COPY};
  struct drm_aigpu_line line = {0};
  unsigned int i;

  CHECK(ag_packet_write(&line, 0, &out) == -E2BIG);
  CHECK(ag_packet_size(NULL) == -EINVAL);
  CHECK(ag_packet_read(NULL, 0, &out) == -EINVAL);
  CHECK(ag_packet_write(NULL, 0, &out) == -EINVAL);
  for (i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i) {
    CHECK(ag_packet_size(&invalid[i]) == -EINVAL);
    CHECK(ag_packet_write(&line, 0, &invalid[i]) == -EINVAL);
  }
  CHECK(!ag_packet_read(&line, 0, &out));
  for (i = 1; i <= 255; ++i) {
    line.bytes[0] = i;
    if (i == 3 || i == 7 || i == 8 || i == 9) {
      CHECK(ag_packet_read(&line, 0, &out) == -EINVAL);
    } else {
      CHECK(ag_packet_read(&line, 0, &out) == -EOPNOTSUPP);
    }
  }
  memset(&line, 0, sizeof(line));
  for (i = 1; i < 64; ++i) {
    line.bytes[i] = 1;
    CHECK(ag_packet_read(&line, 0, &out) == -EINVAL);
    line.bytes[i] = 0;
  }
  line.bytes[0] = 7;
  line.bytes[4] = 1;
  for (i = 1; i < 4; ++i) {
    line.bytes[i] = 1;
    CHECK(ag_packet_read(&line, 0, &out) == -EINVAL);
    line.bytes[i] = 0;
  }
  CHECK(out.opcode == DRM_AIGPU_CMD_COPY && out.arg2 > DRM_AIGPU_COPY_MAX);
}

static void measurement(void) {
  struct ag_batch batch = {0};
  struct ag_batch_cost cost;
  struct ag_instruction op;
  struct ag_batch broken;

  CHECK(!ag_batch_measure(&batch, &cost));
  CHECK(!cost.wire_bytes && !cost.padded_bytes);
  CHECK(ag_batch_get(&batch, 0, &op) == -ENOENT);
  CHECK(!ag_batch_signal(&batch, 0x1000, 0xfeed));
  CHECK(!ag_batch_wait(&batch, 0x1000, 0xfeed, DRM_AIGPU_COMPARE_GE));
  CHECK(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_DMA));
  CHECK(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_GPU));
  CHECK(batch.count == 1 && batch.offset == 64);
  CHECK(!ag_batch_move(&batch, 0x1004, 0x1000, 400000));
  CHECK(!ag_batch_measure(&batch, &cost));
  CHECK(cost.copies == 2 && cost.signals == 1 && cost.waits == 1 && cost.fences == 2);
  CHECK(cost.wire_bytes == 120 && cost.padded_bytes == 128);
  CHECK(cost.read_bytes == 400008 && cost.written_bytes == 400008);
  CHECK(!ag_batch_get(&batch, 4, &op));
  CHECK(op.arg0 == 0x1004 + 400000 - DRM_AIGPU_COPY_MAX);
  CHECK(op.arg1 == op.arg0 - 4 && op.arg2 == DRM_AIGPU_COPY_MAX);
  CHECK(!ag_batch_get(&batch, 5, &op));
  CHECK(op.arg0 == 0x1004 && op.arg2 == 400000 - DRM_AIGPU_COPY_MAX);
  CHECK(ag_batch_get(&batch, 6, &op) == -ENOENT);
  broken = batch;
  ++broken.commands;
  CHECK(ag_batch_measure(&broken, &cost) == -EINVAL);
  broken = batch;
  ++broken.offset;
  CHECK(ag_batch_get(&broken, 0, &op) == -EINVAL);
  broken = batch;
  broken.lines[15].bytes[63] = 0xff;
  CHECK(ag_batch_fence(&broken, 1) == -EINVAL);
  broken = batch;
  broken.count = 17;
  CHECK(ag_batch_measure(&broken, &cost) == -EINVAL);
  CHECK(ag_batch_measure(NULL, &cost) == -EINVAL);
  CHECK(ag_batch_get(&batch, 1, NULL) == -EINVAL);
}

static void atomic_expansion(void) {
  struct ag_batch batch = {0};
  struct ag_batch before;
  struct ag_box a = {4096, 128, 1024};
  struct ag_box b = {1ULL << 30, 128, 1024};
  struct ag_instruction op;
  unsigned int i;

  CHECK(!ag_batch_blit(&batch, &a, &b, 128, 8, 7));
  CHECK(batch.commands == 1);
  CHECK(!ag_batch_get(&batch, 0, &op));
  CHECK(op.arg0 == a.address && op.arg1 == b.address && op.arg2 == 7 * 1024);
  before = batch;
  CHECK(ag_batch_blit(&batch, &a, &b, 120, 8, 7) == -ENOSPC);
  CHECK(ag_batch_blit(&batch, &a, &a, 128, 8, 7) == -EINVAL);
  CHECK(ag_batch_blit(&batch, &a, &b, 129, 8, 7) == -EINVAL);
  CHECK(ag_batch_blit(&batch, &a, &b, 128, 9, 7) == -EINVAL);
  CHECK(ag_batch_blit(&batch, NULL, &b, 128, 9, 7) == -EINVAL);
  a.row_stride = UINT64_MAX;
  CHECK(ag_batch_blit(&batch, &a, &b, 3, 2, 1) == -EINVAL);
  a.plane_stride = UINT64_MAX;
  CHECK(ag_batch_blit(&batch, &a, &b, 3, 1, 2) == -EINVAL);
  CHECK(ag_batch_move(&batch, a.address, b.address, DRM_AIGPU_VA_END) == -EINVAL);
  CHECK(ag_batch_move(&batch, a.address, b.address, 1ULL << 30) == -ENOSPC);
  CHECK(ag_batch_fill64(&batch, a.address, 13, 0) == -EINVAL);
  CHECK(ag_batch_fill64(&batch, a.address + 1, 13, 8) == -EINVAL);
  CHECK(ag_batch_fill64(&batch, a.address, 13, 9) == -EINVAL);
  CHECK(ag_batch_fill64(&batch, a.address, 13, 1ULL << 30) == -ENOSPC);
  CHECK(!memcmp(&batch, &before, sizeof(batch)));
  memset(&batch, 0, sizeof(batch));
  for (i = 0; i < 128; ++i) {
    CHECK(!ag_batch_fence(&batch, 1));
  }
  CHECK(batch.count == 16 && batch.offset == 64 && batch.commands == 128);
  before = batch;
  CHECK(ag_batch_fence(&batch, 1) == -ENOSPC);
  CHECK(!memcmp(&batch, &before, sizeof(batch)));
}

int main(void) {
  wire_encoding();
  rejected();
  measurement();
  atomic_expansion();
  return pass("four command wire packets and transactional builder");
}

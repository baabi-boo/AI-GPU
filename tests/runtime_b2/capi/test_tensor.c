// SPDX-License-Identifier: Apache-2.0
#include "check.h"

#include <aigpu/tensor.h>

static aigpuTensor matrix(aigpuContext context, size_t rows, size_t cols) {
  const size_t shape[2] = {rows, cols};
  aigpuBuffer storage = allocate(context, rows * cols);
  aigpuTensor tensor;
  OK(aigpuTensorContiguous(storage, 1, COUNT(shape), shape, &tensor));
  DROP(storage);
  return tensor;
}

static void set(aigpuStream lane, aigpuTensor tensor, const uint8_t* src, size_t bytes) {
  aigpuBuffer storage;
  OK(aigpuTensorStorage(tensor, &storage));
  upload(lane, storage, src, bytes);
  DROP(storage);
}

static void check(aigpuContext ctx, aigpuStream lane, aigpuTensor tensor,
                  const uint8_t* expected, size_t bytes) {
  uint8_t* actual = malloc(bytes);
  CHECK(actual);
  aigpuBuffer packed = allocate(ctx, bytes);
  aigpuCommand command;
  OK(aigpuCommandTensorPack(packed, tensor, &command));
  run(lane, command);
  readback(lane, packed, actual, bytes);
  CHECK(!memcmp(actual, expected, bytes));
  free(actual);
  DROP(packed);
}

static void views(void) {
  const uint8_t src[] = {0, 1, 2, 3, 4, 5, 6, 7};
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuTensor input = matrix(ctx, 2, 4);
  set(lane, input, src, sizeof(src));
  aigpuTensor permuted, transposed;
  const size_t swap[] = {1, 0};
  OK(aigpuTensorPermute(input, 2, swap, &permuted));
  OK(aigpuTensorTranspose(input, 0, 1, &transposed));
  const uint8_t column_major[] = {0, 4, 1, 5, 2, 6, 3, 7};
  check(ctx, lane, permuted, column_major, sizeof(column_major));
  check(ctx, lane, transposed, column_major, sizeof(column_major));
  DROP(permuted);
  DROP(transposed);

  aigpuTensor selected, row, repeat;
  OK(aigpuTensorSlice(input, 1, 3, 2, -2, &selected));
  const uint8_t odd[] = {3, 1, 7, 5};
  check(ctx, lane, selected, odd, sizeof(odd));
  DROP(selected);
  const size_t first[] = {1, 1}, crop[] = {1, 2}, wider[] = {3, 2};
  OK(aigpuTensorWindow(input, 2, first, crop, &row));
  OK(aigpuTensorBroadcast(row, 2, wider, &repeat));
  DROP(row);
  const uint8_t broadcast[] = {5, 6, 5, 6, 5, 6};
  check(ctx, lane, repeat, broadcast, sizeof(broadcast));
  aigpuCommand cmd;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandTensorFill(repeat, src, 1, &cmd));
  DROP(repeat);
  const size_t flattened[] = {8};
  aigpuTensor vector, windows;
  OK(aigpuTensorReshape(input, 1, flattened, &vector));
  OK(aigpuTensorWindows(vector, 0, 3, 1, 2, &windows));
  DROP(vector);
  aigpuTensorInfo info;
  OK(aigpuTensorGetInfo(windows, &info));
  CHECK(info.rank == 2 && info.shape[0] == 4 && info.shape[1] == 3);
  CHECK(!info.writable && !info.dense && !info.contiguous);
  const uint8_t patches[] = {0, 2, 4, 1, 3, 5, 2, 4, 6, 3, 5, 7};
  check(ctx, lane, windows, patches, sizeof(patches));
  DROP(windows);
  aigpuTensor reversed;
  OK(aigpuTensorReverse(input, 1, &reversed));
  aigpuTensorCopyInfo plan;
  OK(aigpuTensorDescribeCopy(input, reversed, &plan));
  CHECK(plan.logical_bytes == sizeof(src) && plan.blocks * plan.bytes_per_block == sizeof(src));
  CHECK(plan.overlapping_storage && !plan.preserves_padding);
  OK(aigpuCommandTensorCopy(input, reversed, &cmd));
  DROP(reversed);
  run(lane, cmd);
  const uint8_t mirror[] = {3, 2, 1, 0, 7, 6, 5, 4};
  check(ctx, lane, input, mirror, sizeof(mirror));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuTensorReverse(input, 2, &reversed));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuTensorPermute(input, 2, NULL, &reversed));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandTensorFill(input, NULL, 1, &cmd));
  DROP(input);
  DROP(lane);
  DROP(ctx);
}

static void pitched(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  for (size_t trial = 0; trial < 120; ++trial) {
    const size_t h = 2 + trial % 8, w = 1 + trial / 8;
    const size_t pitch = 2 * w + 1 + trial % 5;
    const size_t shape[] = {h, w};
    const ptrdiff_t strides[] = {-(ptrdiff_t)pitch, 2};
    const size_t bytes = 11 + pitch * h;
    uint8_t raw[512], expected[512], packed[512];
    CHECK(bytes <= sizeof(raw));
    memset(raw, 0xb9, bytes);
    memcpy(expected, raw, bytes);
    for (size_t i = 0; i < 2 * w * h; ++i) {
      packed[i] = (uint8_t)(19 * i + trial);
    }
    aigpuBuffer storage = allocate(ctx, bytes), src = allocate(ctx, 2 * h * w);
    upload(lane, storage, raw, bytes);
    upload(lane, src, packed, 2 * h * w);
    aigpuTensor view;
    const size_t origin = 3 + (h - 1) * pitch;
    EXPECT(AIGPU_OUT_OF_RANGE, aigpuTensorStrided(storage, 2, 2, shape, strides, 0, &view));
    OK(aigpuTensorStrided(storage, 2, 2, shape, strides, origin, &view));
    aigpuTensorInfo info;
    OK(aigpuTensorGetInfo(view, &info));
    CHECK(info.rank == 2 && info.shape[0] == h && info.shape[1] == w && !info.shape[2]);
    CHECK(info.origin == origin - 3 && info.strides[0] == strides[0] && info.strides[1] == 2);
    CHECK(info.element_bytes == 2 && info.writable && info.elements == w * h);
    CHECK(info.packed_bytes == 2 * w * h && !info.contiguous && !info.dense);
    aigpuBuffer clip;
    OK(aigpuTensorStorage(view, &clip));
    aigpuBufferInfo span;
    OK(aigpuBufferGetInfo(clip, &span));
    CHECK(span.offset == 3 && span.bytes == info.origin + 2 * w);
    DROP(clip);
    aigpuCommand command;
    OK(aigpuCommandTensorUnpack(view, src, &command));
    DROP(src);
    run(lane, command);
    for (size_t r = 0; r < h; ++r) {
      const size_t start = 3 + (h - 1 - r) * pitch;
      memcpy(expected + start, packed + 2 * r * w, 2 * w);
      for (size_t c = 0; c < w; ++c) {
        const size_t coord[] = {r, c};
        size_t a, b;
        OK(aigpuTensorOffset(view, 2, coord, &a));
        OK(aigpuTensorLinearOffset(view, r * w + c, &b));
        CHECK(a == b && a + 3 == start + 2 * c);
      }
    }
    readback(lane, storage, raw, bytes);
    CHECK(!memcmp(raw, expected, bytes));
    check(ctx, lane, view, packed, 2 * h * w);
    uint8_t fill[2] = {0, 171};
    OK(aigpuCommandTensorFill(view, fill, 2, &command));
    fill[1] = 0;
    DROP(view);
    run(lane, command);
    readback(lane, storage, raw, bytes);
    for (size_t i = 0; i < bytes; ++i) {
      uint8_t wanted = 0xb9;
      if (i >= 3 && i < 3 + h * pitch && (i - 3) % pitch < 2 * w) {
        wanted = (i - 3) % pitch % 2 ? 171 : 0;
      }
      CHECK(raw[i] == wanted);
    }
    DROP(storage);
  }
  DROP(lane);
  DROP(ctx);
}

static void routing(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  const uint8_t values[] = {0, 1, 2, 3, 4, 5, 6, 7};
  aigpuTensor input = matrix(ctx, 2, 4);
  set(lane, input, values, sizeof(values));
  aigpuTensor parts[] = {matrix(ctx, 2, 1), matrix(ctx, 2, 3)};
  aigpuCommand cmd;
  OK(aigpuCommandTensorSplit(2, parts, 1, input, &cmd));
  run(lane, cmd);
  const uint8_t rest[] = {1, 2, 3, 5, 6, 7};
  check(ctx, lane, parts[1], rest, sizeof(rest));
  aigpuTensor order[] = {parts[1], parts[0]};
  OK(aigpuCommandTensorConcat(input, 1, 2, order, &cmd));
  run(lane, cmd);
  DROP(parts[0]);
  const uint8_t rotated[] = {1, 2, 3, 0, 5, 6, 7, 4};
  check(ctx, lane, input, rotated, sizeof(rotated));
  const uint8_t list[] = {1, 0, 0, 0, 255, 255, 255, 255, 1, 0, 0, 0};
  aigpuBuffer indices = allocate(ctx, sizeof(list));
  upload(lane, indices, list, sizeof(list));
  aigpuAxisIndex axis = {indices, AIGPU_INDEX_I32, 0};
  OK(aigpuCommandTensorGather(parts[1], input, 1, &axis, &cmd));
  fail_work(lane, cmd, AIGPU_OUT_OF_RANGE);
  check(ctx, lane, parts[1], rest, sizeof(rest));
  axis.allow_negative = 1;
  OK(aigpuCommandTensorGather(parts[1], input, 1, &axis, &cmd));
  run(lane, cmd);
  const uint8_t gathered[] = {2, 0, 2, 6, 4, 6};
  check(ctx, lane, parts[1], gathered, sizeof(gathered));
  const uint8_t updates[] = {10, 11, 12, 20, 21, 22};
  set(lane, parts[1], updates, sizeof(updates));
  OK(aigpuCommandTensorScatter(input, parts[1], 1, &axis, AIGPU_REJECT_DUPLICATES, &cmd));
  fail_work(lane, cmd, AIGPU_INVALID_ARGUMENT);
  check(ctx, lane, input, rotated, sizeof(rotated));
  OK(aigpuCommandTensorScatter(input, parts[1], 1, &axis, AIGPU_KEEP_FIRST, &cmd));
  run(lane, cmd);
  const uint8_t initial[] = {1, 10, 3, 11, 5, 20, 7, 21};
  check(ctx, lane, input, initial, sizeof(initial));
  OK(aigpuCommandTensorScatter(input, parts[1], 1, &axis, AIGPU_KEEP_LAST, &cmd));
  DROP(parts[1]);
  DROP(indices);
  run(lane, cmd);
  const uint8_t final[] = {1, 12, 3, 11, 5, 22, 7, 21};
  check(ctx, lane, input, final, sizeof(final));
  aigpuTensor padded = matrix(ctx, 4, 8);
  const size_t before[] = {1, 2};
  OK(aigpuCommandTensorPad(padded, input, 2, before, AIGPU_PAD_REFLECT, NULL, 0, &cmd));
  run(lane, cmd);
  uint8_t expected[32];
  const size_t column[] = {2, 1, 0, 1, 2, 3, 2, 1};
  for (size_t i = 0; i < sizeof(expected); ++i) {
    expected[i] = final[(1 - (i / 8) % 2) * 4 + column[i % 8]];
  }
  check(ctx, lane, padded, expected, sizeof(expected));
  uint8_t value = 0x91;
  OK(aigpuCommandTensorPad(padded, input, 2, before, AIGPU_PAD_CONSTANT, &value, 1, &cmd));
  DROP(input);
  run(lane, cmd);
  memset(expected, value, sizeof(expected));
  memcpy(expected + 10, final, 4);
  memcpy(expected + 18, final + 4, 4);
  check(ctx, lane, padded, expected, sizeof(expected));
  DROP(padded);
  DROP(lane);
  DROP(ctx);
}

int main(void) {
  views();
  pitched();
  routing();
  puts("runtime_b2 C tensor: PASS");
  return 0;
}

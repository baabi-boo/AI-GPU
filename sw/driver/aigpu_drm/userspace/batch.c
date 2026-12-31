// SPDX-License-Identifier: Apache-2.0
#include "batch.h"

#include <errno.h>
#include <string.h>

static void ag_count(struct ag_batch_cost *cost, const struct ag_instruction *op) {
  switch (op->opcode) {
  case DRM_AIGPU_CMD_COPY:
    ++cost->copies;
    cost->read_bytes += op->arg2;
    cost->written_bytes += op->arg2;
    break;
  case DRM_AIGPU_CMD_FENCE:
    ++cost->fences;
    break;
  case DRM_AIGPU_CMD_SIGNAL:
    ++cost->signals;
    cost->written_bytes += 8;
    break;
  case DRM_AIGPU_CMD_WAIT:
    // Count one successful probe. More can be required at run time.
    ++cost->waits;
    cost->read_bytes += 8;
    break;
  }
}

static int ag_scan(const struct ag_batch *batch, struct ag_batch_cost *cost,
                   __u32 index, struct ag_instruction *selected) {
  const struct drm_aigpu_line empty = {0};
  struct ag_batch_cost result = {0};
  struct ag_instruction saved = {0};
  __u32 commands = 0;
  __u32 offset = 0;
  __u32 i;

  if (!batch || batch->count > DRM_AIGPU_MAX_LINES) {
    return -EINVAL;
  }
  for (i = 0; i < batch->count; ++i) {
    offset = 0;
    while (offset < DRM_AIGPU_LINE_BYTES) {
      struct ag_instruction instruction;
      int size = ag_packet_read(&batch->lines[i], offset, &instruction);

      if (size < 0) {
        return size;
      }
      if (!size) {
        if (!offset) {
          return -EINVAL;
        }
        break;
      }
      ag_count(&result, &instruction);
      if (commands == index) {
        saved = instruction;
      }
      offset += size;
      result.wire_bytes += size;
      ++commands;
    }
  }
  if (batch->commands != commands || batch->offset != offset) {
    return -EINVAL;
  }
  for (; i < DRM_AIGPU_MAX_LINES; ++i) {
    if (memcmp(&batch->lines[i], &empty, sizeof(empty))) {
      return -EINVAL;
    }
  }
  if (selected) {
    if (index >= commands) {
      return -ENOENT;
    }
    *selected = saved;
  }
  result.padded_bytes = batch->count * DRM_AIGPU_LINE_BYTES;
  if (cost) {
    *cost = result;
  }
  return 0;
}

int ag_batch_validate(const struct ag_batch *batch) {
  return ag_scan(batch, NULL, 0, NULL);
}

int ag_batch_measure(const struct ag_batch *batch, struct ag_batch_cost *cost) {
  if (!cost) {
    return -EINVAL;
  }
  return ag_scan(batch, cost, 0, NULL);
}

int ag_batch_get(const struct ag_batch *batch, __u32 index, struct ag_instruction *instruction) {
  if (!instruction) {
    return -EINVAL;
  }
  return ag_scan(batch, NULL, index, instruction);
}

int ag_append_packet(struct ag_batch *batch, const struct ag_instruction *instruction) {
  __u32 count = batch->count;
  __u32 offset = batch->offset;
  int size = ag_packet_size(instruction);

  if (size < 0) {
    return size;
  }
  if (!count || DRM_AIGPU_LINE_BYTES - offset < (unsigned int)size) {
    if (count == DRM_AIGPU_MAX_LINES) {
      return -ENOSPC;
    }
    ++count;
    offset = 0;
  }
  size = ag_packet_write(&batch->lines[count - 1], offset, instruction);
  if (size < 0) {
    return size;
  }
  batch->count = count;
  batch->offset = offset + size;
  ++batch->commands;
  return 0;
}

int ag_batch_push(struct ag_batch *batch, const struct ag_instruction *instruction) {
  int rc = ag_batch_validate(batch);

  return rc ? rc : ag_append_packet(batch, instruction);
}

int ag_batch_signal(struct ag_batch *batch, __u64 address, __u64 value) {
  const struct ag_instruction op = {address, value, 0, DRM_AIGPU_CMD_SIGNAL};

  return ag_batch_push(batch, &op);
}

int ag_batch_wait(struct ag_batch *batch, __u64 address, __u64 target, __u32 compare) {
  const struct ag_instruction op = {address, target, compare, DRM_AIGPU_CMD_WAIT};

  return ag_batch_push(batch, &op);
}

int ag_batch_fence(struct ag_batch *batch, __u32 scope) {
  const struct ag_instruction op = {scope, 0, 0, DRM_AIGPU_CMD_FENCE};

  return ag_batch_push(batch, &op);
}

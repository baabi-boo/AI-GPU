// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include <aigpu/packet.h>
#include "../memory/memory.h"

static int ag_wire_size(__u32 opcode) {
  switch (opcode) {
  case DRM_AIGPU_CMD_COPY:
  case DRM_AIGPU_CMD_WAIT:
    return 28;
  case DRM_AIGPU_CMD_FENCE:
    return 8;
  case DRM_AIGPU_CMD_SIGNAL:
    return 20;
  default:
    return -EOPNOTSUPP;
  }
}

int ag_packet_size(const struct ag_instruction *instruction) {
  if (!instruction) {
    return -EINVAL;
  }
  switch (instruction->opcode) {
  case DRM_AIGPU_CMD_COPY:
    if (!ag_user_range(instruction->arg0, instruction->arg2)
        || !ag_user_range(instruction->arg1, instruction->arg2)) {
      return -EINVAL;
    }
    if (instruction->arg2 > DRM_AIGPU_COPY_MAX) {
      return -E2BIG;
    }
    break;
  case DRM_AIGPU_CMD_FENCE:
    if (!instruction->arg0 || instruction->arg0 > (DRM_AIGPU_FENCE_DMA | DRM_AIGPU_FENCE_GPU)
        || instruction->arg1 || instruction->arg2) {
      return -EINVAL;
    }
    break;
  case DRM_AIGPU_CMD_WAIT:
  case DRM_AIGPU_CMD_SIGNAL:
    if (!ag_user_range(instruction->arg0, 8) || (instruction->arg0 & 7)
        || (instruction->opcode == DRM_AIGPU_CMD_SIGNAL && instruction->arg2)
        || instruction->arg2 > DRM_AIGPU_COMPARE_NE) {
      return -EINVAL;
    }
    break;
  default:
    return -EOPNOTSUPP;
  }
  return ag_wire_size(instruction->opcode);
}

static __u64 ag_decode_arg(const __u8 *bytes, unsigned int count) {
  __u64 result = 0;
  unsigned int i;

  for (i = 0; i < count; ++i) {
    result |= (__u64)bytes[i] << (8 * i);
  }
  return result;
}

static bool ag_zero_span(const __u8 *bytes, unsigned int count) {
  unsigned int i;

  for (i = 0; i < count; ++i) {
    if (bytes[i]) {
      return false;
    }
  }
  return true;
}

int ag_packet_read(const struct drm_aigpu_line *line, unsigned int offset, struct ag_instruction *out) {
  struct ag_instruction value = {0};
  const __u8 *bytes;
  int size;
  int rc;

  if (!line || !out || offset > DRM_AIGPU_LINE_BYTES || (offset & 3)) {
    return -EINVAL;
  }
  if (offset == DRM_AIGPU_LINE_BYTES) {
    return 0;
  }
  bytes = line->bytes + offset;
  if (!bytes[0]) {
    return ag_zero_span(bytes, DRM_AIGPU_LINE_BYTES - offset) ? 0 : -EINVAL;
  }
  if (bytes[1] || bytes[2] || bytes[3]) {
    return -EINVAL;
  }
  value.opcode = bytes[0];
  size = ag_wire_size(value.opcode);
  if (size < 0) {
    return size;
  }
  if ((unsigned int)size > DRM_AIGPU_LINE_BYTES - offset) {
    return -EMSGSIZE;
  }
  value.arg0 = ag_decode_arg(bytes + 4, size == 8 ? 4 : 8);
  if (size >= 20) {
    value.arg1 = ag_decode_arg(bytes + 12, 8);
  }
  if (size >= 28) {
    value.arg2 = ag_decode_arg(bytes + 20, 8);
  }
  rc = ag_packet_size(&value);
  if (rc > 0) {
    *out = value;
  }
  return rc;
}

static void ag_encode_arg(__u8 *bytes, __u64 value, unsigned int count) {
  unsigned int i;

  for (i = 0; i < count; ++i) {
    bytes[i] = value >> (8 * i);
  }
}

int ag_packet_write(struct drm_aigpu_line *line, unsigned int offset,
                    const struct ag_instruction *instruction) {
  __u8 *bytes;
  int size;

  if (!line || offset > DRM_AIGPU_LINE_BYTES || (offset & 3)) {
    return -EINVAL;
  }
  size = ag_packet_size(instruction);
  if (size < 0) {
    return size;
  }
  if ((unsigned int)size > DRM_AIGPU_LINE_BYTES - offset) {
    return -EMSGSIZE;
  }
  bytes = line->bytes + offset;
  if (!ag_zero_span(bytes, size)) {
    return -EEXIST;
  }
  bytes[0] = instruction->opcode;
  ag_encode_arg(bytes + 4, instruction->arg0, size == 8 ? 4 : 8);
  if (size >= 20) {
    ag_encode_arg(bytes + 12, instruction->arg1, 8);
  }
  if (size >= 28) {
    ag_encode_arg(bytes + 20, instruction->arg2, 8);
  }
  return size;
}

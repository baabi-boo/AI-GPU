// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static int ag_check_pages(const struct ag_space *space, __u64 address, __u64 bytes, __u32 access) {
  __u64 end = address + bytes;
  __u64 page = address - address % DRM_AIGPU_PAGE_BYTES;

  // A sparse target is legal at submission. Its translation must exist
  // and allow the access, but residency is demand-paged at execution.
  while (page < end) {
    struct ag_walk walk;
    int rc = ag_walk_page(space, page, access, &walk);

    if (rc) {
      return rc;
    }
    page += DRM_AIGPU_PAGE_BYTES;
  }
  return 0;
}

int ag_validate_instruction(const struct ag_space *space, const struct ag_instruction *op) {
  int rc = ag_packet_size(op);

  if (rc < 0) {
    return rc;
  }
  switch (op->opcode) {
  case DRM_AIGPU_CMD_COPY:
    rc = ag_check_pages(space, op->arg1, op->arg2, DRM_AIGPU_ACCESS_READ);
    if (rc) {
      return rc;
    }
    return ag_check_pages(space, op->arg0, op->arg2, DRM_AIGPU_ACCESS_WRITE);
  case DRM_AIGPU_CMD_SIGNAL:
    return ag_check_pages(space, op->arg0, 8, DRM_AIGPU_ACCESS_WRITE);
  case DRM_AIGPU_CMD_WAIT:
    return ag_check_pages(space, op->arg0, 8, DRM_AIGPU_ACCESS_READ);
  case DRM_AIGPU_CMD_FENCE:
    return 0;
  default:
    return -EOPNOTSUPP;
  }
}

static int ag_validate_batch(const struct ag_queue *queue, const struct drm_aigpu_submit *request,
                             const struct ag_space *space) {
  const struct drm_aigpu_line empty = {0};
  __u32 i;

  if (queue->state != DRM_AIGPU_QUEUE_OPEN) {
    return -EPIPE;
  }
  if (!request->count || request->count > DRM_AIGPU_MAX_LINES || request->publish > 1) {
    return -EINVAL;
  }
  if (request->revision != space->revision || queue->submitted != request->expected) {
    return -ESTALE;
  }
  if (request->publish && queue->posted != queue->submitted) {
    return -EBUSY;
  }
  for (i = request->count; i < DRM_AIGPU_MAX_LINES; ++i) {
    if (memcmp(&request->lines[i], &empty, sizeof(empty))) {
      return -EINVAL;
    }
  }
  return 0;
}

static int ag_unpack(const struct ag_space *space, const struct drm_aigpu_submit *request,
                     struct ag_instruction *commands, __u32 *decoded) {
  __u32 count = 0;
  __u32 i;

  for (i = 0; i < request->count; ++i) {
    const struct drm_aigpu_line *line = &request->lines[i];
    unsigned int offset = 0;

    while (offset < DRM_AIGPU_LINE_BYTES) {
      int size = ag_packet_read(line, offset, &commands[count]);
      int rc;

      if (size < 0) {
        return size;
      }
      if (!size) {
        if (!offset) {
          return -EINVAL;
        }
        break;
      }
      rc = ag_validate_instruction(space, &commands[count]);
      if (rc) {
        return rc;
      }
      offset += size;
      ++count;
    }
  }
  *decoded = count;
  return 0;
}

static void ag_accept(struct ag_queue *queue, struct drm_aigpu_submit *request,
                      const struct ag_instruction *commands, __u32 count) {
  __u32 i;

  request->first = queue->submitted + 1;
  for (i = 0; i < count; ++i) {
    __u64 sequence = ++queue->submitted;
    struct ag_entry *entry = &queue->entries[ag_slot(queue, sequence)];

    memset(entry, 0, sizeof(*entry));
    entry->sequence = sequence;
    entry->instruction = commands[i];
    entry->revision = request->revision;
    entry->cookie = request->cookie;
  }
  if (request->publish) {
    queue->posted = queue->submitted;
  }
  request->last = queue->submitted;
}

int ag_submit_command(struct ag_file *file, struct drm_aigpu_submit *request) {
  struct ag_instruction *commands;
  struct ag_space *space;
  struct ag_queue *queue;
  __u32 count;
  int rc = ag_scheduler_open(file, request->context, &space);

  if (rc) {
    return rc;
  }
  queue = ag_queue_find(space, request->queue);
  if (!queue) {
    return -ENOENT;
  }
  rc = ag_validate_batch(queue, request, space);
  if (rc) {
    return rc;
  }
  // The shortest admitted packet is an eight-byte fence. Decode in
  // scratch to preserve all retained slots on any rejected submission.
  commands = ag_zeroed(request->count * (DRM_AIGPU_LINE_BYTES / 8) * sizeof(*commands));
  if (!commands) {
    return -ENOMEM;
  }
  rc = ag_unpack(space, request, commands, &count);
  if (!rc) {
    if (count > AG_MAX_U64 - queue->submitted) {
      rc = -EOVERFLOW;
    } else if (count > queue->capacity - (queue->submitted - queue->completed)) {
      rc = -ENOSPC;
    } else {
      ag_accept(queue, request, commands, count);
    }
  }
  ag_delete(commands);
  return rc;
}

int ag_doorbell_command(struct ag_file *file, struct drm_aigpu_doorbell *request) {
  struct ag_space *space;
  struct ag_queue *queue;
  int rc = ag_scheduler_open(file, request->context, &space);

  if (rc) {
    return rc;
  }
  queue = ag_queue_find(space, request->queue);
  if (!queue) {
    return -ENOENT;
  }
  if (queue->state != DRM_AIGPU_QUEUE_OPEN) {
    return -EPIPE;
  }
  if (request->expected != queue->posted) {
    return -ESTALE;
  }
  if (request->through <= queue->posted || request->through > queue->submitted) {
    return -ERANGE;
  }
  queue->posted = request->through;
  return 0;
}

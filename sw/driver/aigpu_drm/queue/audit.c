// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

static bool ag_valid_entry(const struct ag_space *space, const struct ag_queue *queue,
                           __u64 sequence) {
  const struct ag_entry *entry = &queue->entries[ag_slot(queue, sequence)];
  const struct ag_instruction *op = &entry->instruction;

  if (entry->sequence != sequence || !entry->revision || entry->revision > space->revision
      || ag_packet_size(op) < 0 || entry->attempts > queue->attempts
      || entry->last_serial > queue->last_serial || !!entry->last_serial != !!entry->attempts) {
    return false;
  }
  if (entry->has_observation && (op->opcode != DRM_AIGPU_CMD_WAIT || !entry->attempts)) {
    return false;
  }
  if (sequence <= queue->completed) {
    if (!entry->attempts || (op->opcode == DRM_AIGPU_CMD_WAIT && !entry->has_observation)) {
      return false;
    }
  } else {
    if ((sequence > queue->posted || sequence > queue->completed + 1) && entry->attempts) {
      return false;
    }
    if (entry->revision == space->revision && ag_validate_instruction(space, op)) {
      return false;
    }
  }
  return true;
}

static bool ag_valid_terminal(const struct ag_queue *queue) {
  if ((queue->state == DRM_AIGPU_QUEUE_FAILED) != (queue->error < 0) || queue->error > 0) {
    return false;
  }
  switch (queue->state) {
  case DRM_AIGPU_QUEUE_OPEN:
  case DRM_AIGPU_QUEUE_ABORTED:
    return true;
  case DRM_AIGPU_QUEUE_DRAINING:
    return queue->posted == queue->submitted && queue->completed < queue->posted;
  case DRM_AIGPU_QUEUE_CLOSED:
    return queue->completed == queue->submitted;
  case DRM_AIGPU_QUEUE_FAILED:
    return queue->completed < queue->posted;
  default:
    return false;
  }
}

static bool ag_valid_stall(const struct ag_space *space, const struct ag_queue *queue) {
  const struct ag_entry *entry;

  if (!queue->blocked) {
    return !queue->fault_ticket;
  }
  if (!ag_posted(queue)) {
    return false;
  }
  entry = &queue->entries[ag_slot(queue, queue->completed + 1)];
  if (!entry->attempts || entry->last_serial != queue->last_serial) {
    return false;
  }
  switch (queue->blocked) {
  case DRM_AIGPU_WAIT_VALUE:
    return entry->has_observation && !queue->fault_ticket;
  case DRM_AIGPU_WAIT_FAULT:
    return queue->fault_ticket && queue->fault_ticket <= space->fault_count;
  default:
    return false;
  }
}

static bool ag_valid_queue(const struct ag_space *space, const struct ag_queue *queue, __u32 lane) {
  __u64 failures = queue->state == DRM_AIGPU_QUEUE_FAILED ? 1 : 0;
  __u64 pending;
  __u32 i;

  if (!queue->handle || queue->lane != lane || !(space->context->reservation.queues & ag_lane_bit(lane))
      || queue->capacity < DRM_AIGPU_QUEUE_MIN || queue->capacity > DRM_AIGPU_QUEUE_MAX
      || (queue->capacity & (queue->capacity - 1)) || queue->completed > queue->posted
      || queue->posted > queue->submitted || queue->submitted - queue->completed > queue->capacity
      || queue->last_serial > space->scheduler->serial || queue->attempts > queue->last_serial
      || queue->attempts < queue->completed || !ag_valid_terminal(queue) || !ag_valid_stall(space, queue)) {
    return false;
  }
  pending = queue->attempts - queue->completed;
  if (queue->waits > pending || queue->misses > pending - queue->waits
      || pending - queue->waits - queue->misses != failures) {
    return false;
  }
  for (i = 0; i < queue->capacity && i < queue->submitted; ++i) {
    if (!ag_valid_entry(space, queue, queue->submitted - i)) {
      return false;
    }
  }
  return true;
}

int ag_queue_verify(const struct ag_space *space) {
  const struct ag_scheduler *scheduler = space->scheduler;
  __u64 attempts = 0;
  __u32 i;

  if (!scheduler) {
    return 0;
  }
  if (scheduler->cursor >= DRM_AIGPU_QUEUE_LANES) {
    return -EUCLEAN;
  }
  for (i = 0; i < DRM_AIGPU_QUEUE_LANES; ++i) {
    const struct ag_queue *queue = scheduler->queues[i];
    __u32 j;

    if (!queue) {
      continue;
    }
    if (!ag_valid_queue(space, queue, i) || queue->attempts > scheduler->serial - attempts) {
      return -EUCLEAN;
    }
    for (j = 0; j < i; ++j) {
      if (scheduler->queues[j] && scheduler->queues[j]->handle == queue->handle) {
        return -EUCLEAN;
      }
    }
    attempts += queue->attempts;
  }
  return 0;
}

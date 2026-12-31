// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

#define AG_PENDING_VALUE 1

struct ag_issue {
  struct ag_space *space;
  struct ag_queue *queue;
  struct ag_entry *entry;
  struct drm_aigpu_step *step;
  struct drm_aigpu_transfer *transfer;
};

static bool ag_satisfied(__u64 observed, __u64 target, __u64 compare) {
  switch (compare) {
  case DRM_AIGPU_COMPARE_EQ:
    return observed == target;
  case DRM_AIGPU_COMPARE_GE:
    return observed >= target;
  case DRM_AIGPU_COMPARE_GT:
    return observed > target;
  case DRM_AIGPU_COMPARE_NE:
    return observed != target;
  default:
    return false;
  }
}

static void ag_account(struct ag_issue *issue, __u64 read, __u64 written) {
  struct ag_queue *queue = issue->queue;

  queue->read_bytes = ag_saturate_add(queue->read_bytes, read);
  queue->written_bytes = ag_saturate_add(queue->written_bytes, written);
  issue->step->read_bytes += read;
  issue->step->written_bytes += written;
}

static int ag_wait_value(struct ag_issue *issue) {
  const struct ag_instruction *op = &issue->entry->instruction;
  struct drm_aigpu_transfer *transfer = issue->transfer;
  __u64 observed = 0;
  unsigned int i;
  int rc;

  transfer->operation = DRM_AIGPU_TRANSFER_DOWNLOAD;
  transfer->bytes = 8;
  transfer->source.offset = op->arg0;
  rc = ag_transfer(issue->space, transfer);
  if (rc) {
    return rc;
  }
  ag_account(issue, transfer->bytes, 0);
  for (i = 0; i < 8; ++i) {
    observed |= (__u64)transfer->data[i] << (8 * i);
  }
  issue->entry->has_observation = true;
  issue->entry->observed = observed;
  return ag_satisfied(observed, op->arg1, op->arg2) ? 0 : AG_PENDING_VALUE;
}

static int ag_write_value(struct ag_issue *issue) {
  const struct ag_instruction *op = &issue->entry->instruction;
  struct drm_aigpu_transfer *transfer = issue->transfer;
  unsigned int i;
  int rc;

  transfer->operation = DRM_AIGPU_TRANSFER_UPLOAD;
  transfer->bytes = 8;
  transfer->destination.offset = op->arg0;
  for (i = 0; i < 8; ++i) {
    transfer->data[i] = op->arg1 >> (8 * i);
  }
  rc = ag_transfer(issue->space, transfer);
  if (!rc) {
    ag_account(issue, 0, transfer->bytes);
  }
  return rc;
}

static int ag_copy_bytes(struct ag_issue *issue) {
  const struct ag_instruction *op = &issue->entry->instruction;
  struct drm_aigpu_transfer *transfer = issue->transfer;
  int rc;

  transfer->operation = DRM_AIGPU_TRANSFER_COPY;
  transfer->bytes = op->arg2;
  transfer->destination.offset = op->arg0;
  transfer->source.offset = op->arg1;
  rc = ag_transfer(issue->space, transfer);
  if (!rc) {
    ag_account(issue, transfer->bytes, transfer->bytes);
  }
  return rc;
}

static int ag_execute(struct ag_issue *issue) {
  // The issue lock covers the entire command. A fence reaches the
  // head only after all earlier writes on this queue are visible.
  if (issue->entry->revision != issue->space->revision) {
    return -ESTALE;
  }
  memset(issue->transfer, 0, sizeof(*issue->transfer));
  switch (issue->entry->instruction.opcode) {
  case DRM_AIGPU_CMD_COPY:
    return ag_copy_bytes(issue);
  case DRM_AIGPU_CMD_SIGNAL:
    return ag_write_value(issue);
  case DRM_AIGPU_CMD_WAIT:
    return ag_wait_value(issue);
  case DRM_AIGPU_CMD_FENCE:
    return 0;
  default:
    return -EUCLEAN;
  }
}

static void ag_stall(struct ag_issue *issue, __u32 reason, __u64 ticket) {
  struct ag_queue *queue = issue->queue;

  if (reason != queue->blocked || ticket != queue->fault_ticket) {
    ag_queue_event(issue->space, queue, DRM_AIGPU_EVENT_QUEUE_BLOCKED);
  }
  queue->blocked = reason;
  queue->fault_ticket = ticket;
}

static void ag_retire(struct ag_issue *issue) {
  struct ag_queue *queue = issue->queue;

  ++issue->step->moved;
  ++queue->completed;
  if (queue->completed == queue->posted) {
    if (queue->state == DRM_AIGPU_QUEUE_DRAINING) {
      queue->state = DRM_AIGPU_QUEUE_CLOSED;
      ag_queue_event(issue->space, queue, DRM_AIGPU_EVENT_QUEUE_CLOSED);
    } else {
      ag_queue_event(issue->space, queue, DRM_AIGPU_EVENT_QUEUE_IDLE);
    }
  }
}

static bool ag_issue_once(struct ag_issue *issue) {
  struct ag_queue *queue = issue->queue;
  struct ag_entry *entry = issue->entry;
  struct ag_space *space = issue->space;
  int rc;

  issue->step->serviced |= ag_lane_bit(queue->lane);
  ++issue->step->attempted;
  ++queue->attempts;
  ++entry->attempts;
  queue->last_serial = ++space->scheduler->serial;
  entry->last_serial = queue->last_serial;
  rc = ag_execute(issue);
  if (rc == AG_PENDING_VALUE) {
    ++queue->waits;
    ag_stall(issue, DRM_AIGPU_WAIT_VALUE, 0);
    return false;
  }
  if ((rc == -EAGAIN || rc == -EBUSY) && space->fault.ticket) {
    ++queue->misses;
    ag_stall(issue, DRM_AIGPU_WAIT_FAULT, space->fault.ticket);
    return false;
  }
  queue->blocked = DRM_AIGPU_WAIT_NONE;
  queue->fault_ticket = 0;
  if (rc) {
    queue->state = DRM_AIGPU_QUEUE_FAILED;
    queue->error = rc;
    ag_queue_event(space, queue, DRM_AIGPU_EVENT_QUEUE_FAILED);
    return false;
  }
  ag_retire(issue);
  return true;
}

static struct ag_queue *ag_next_queue(struct ag_scheduler *scheduler, __u64 rejected) {
  __u32 n;

  for (n = 0; n < DRM_AIGPU_QUEUE_LANES; ++n) {
    __u32 i = (scheduler->cursor + n) % DRM_AIGPU_QUEUE_LANES;
    struct ag_queue *queue = scheduler->queues[i];

    if (queue && !(rejected & ag_lane_bit(i)) && ag_posted(queue)) {
      scheduler->cursor = (i + 1) % DRM_AIGPU_QUEUE_LANES;
      return queue;
    }
  }
  return NULL;
}

static void ag_step_status(const struct ag_scheduler *scheduler, struct drm_aigpu_step *step) {
  __u32 i;

  step->serial = scheduler->serial;
  for (i = 0; i < DRM_AIGPU_QUEUE_LANES; ++i) {
    const struct ag_queue *queue = scheduler->queues[i];
    __u64 lane = ag_lane_bit(i);

    if (!queue) {
      continue;
    }
    if (queue->state == DRM_AIGPU_QUEUE_FAILED) {
      step->failed |= lane;
    }
    if (ag_running(queue) && queue->posted < queue->submitted) {
      step->staged |= lane;
    }
    if (!ag_posted(queue)) {
      continue;
    }
    if (queue->blocked == DRM_AIGPU_WAIT_FAULT) {
      step->faulted |= lane;
    } else if (queue->blocked == DRM_AIGPU_WAIT_VALUE) {
      step->waiting |= lane;
    } else {
      step->ready |= lane;
    }
  }
}

static void ag_dispatch(struct ag_space *space, struct drm_aigpu_step *step,
                        struct drm_aigpu_transfer *transfer) {
  struct ag_issue issue = { .space = space, .step = step, .transfer = transfer };
  __u64 waiting = 0;
  __u64 missing = 0;

  while (step->attempted < step->budget) {
    struct ag_queue *queue = ag_next_queue(space->scheduler, waiting | missing);

    if (!queue) {
      break;
    }
    issue.queue = queue;
    issue.entry = ag_pending(queue);
    if (ag_issue_once(&issue)) {
      // A copy can update a counter just as a signal can. Recheck
      // sleeping comparisons only after a command has written bytes.
      if (issue.entry->instruction.opcode == DRM_AIGPU_CMD_COPY
          || issue.entry->instruction.opcode == DRM_AIGPU_CMD_SIGNAL) {
        waiting = 0;
      }
    } else if (queue->blocked == DRM_AIGPU_WAIT_FAULT) {
      missing |= ag_lane_bit(queue->lane);
    } else if (queue->blocked == DRM_AIGPU_WAIT_VALUE) {
      waiting |= ag_lane_bit(queue->lane);
    }
  }
  ag_step_status(space->scheduler, step);
}

int ag_step_command(struct ag_file *file, struct drm_aigpu_step *request) {
  struct ag_space *space;
  struct drm_aigpu_transfer *transfer;
  struct drm_aigpu_step step = {0};
  int rc;

  if (request->reserved || !request->budget || request->budget > DRM_AIGPU_STEP_MAX) {
    return -EINVAL;
  }
  rc = ag_scheduler_open(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (space->scheduler->serial > AG_MAX_U64 - request->budget) {
    return -EOVERFLOW;
  }
  transfer = ag_zeroed(sizeof(*transfer));
  if (!transfer) {
    return -ENOMEM;
  }
  step.header = request->header;
  step.context = request->context;
  step.budget = request->budget;
  ag_dispatch(space, &step, transfer);
  ag_delete(transfer);
  *request = step;
  return 0;
}

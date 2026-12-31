// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

int ag_scheduler_open(struct ag_file *file, __u64 context, struct ag_space **out) {
  struct ag_space *space;
  int rc;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_SOFTWARE_QUEUES)) {
    return -EOPNOTSUPP;
  }
  rc = ag_open_space(file, context, &space);
  if (rc) {
    return rc;
  }
  if (!space->scheduler) {
    space->scheduler = ag_zeroed(sizeof(*space->scheduler));
    if (!space->scheduler) {
      return -ENOMEM;
    }
  }
  *out = space;
  return 0;
}

void ag_queue_clear(struct ag_space *space) {
  __u32 i;

  if (!space->scheduler) {
    return;
  }
  for (i = 0; i < DRM_AIGPU_QUEUE_LANES; ++i) {
    ag_delete(space->scheduler->queues[i]);
  }
  ag_delete(space->scheduler);
  space->scheduler = NULL;
}

struct ag_queue *ag_queue_find(const struct ag_space *space, __u64 handle) {
  __u32 i;

  for (i = 0; i < DRM_AIGPU_QUEUE_LANES; ++i) {
    struct ag_queue *queue = space->scheduler->queues[i];

    if (queue && queue->handle == handle) {
      return queue;
    }
  }
  return NULL;
}

static int ag_queue_create(struct ag_space *space, const struct drm_aigpu_queue *request,
                           struct ag_queue **out) {
  struct ag_device *device = space->file->device;
  struct ag_queue *queue;
  __u32 capacity = request->capacity;
  __u32 lane = request->lane;

  if (request->queue || lane >= DRM_AIGPU_QUEUE_LANES || capacity < DRM_AIGPU_QUEUE_MIN
      || capacity > DRM_AIGPU_QUEUE_MAX || (capacity & (capacity - 1))) {
    return -EINVAL;
  }
  if (!(space->context->reservation.queues & ag_lane_bit(lane))) {
    return -EACCES;
  }
  if (space->scheduler->queues[lane]) {
    return -EBUSY;
  }
  if (!device->next_queue) {
    return -EOVERFLOW;
  }
  queue = ag_zeroed(sizeof(*queue) + capacity * sizeof(struct ag_entry));
  if (!queue) {
    return -ENOMEM;
  }
  queue->handle = device->next_queue++;
  queue->lane = lane;
  queue->capacity = capacity;
  queue->state = DRM_AIGPU_QUEUE_OPEN;
  space->scheduler->queues[lane] = queue;
  *out = queue;
  return 0;
}

static void ag_queue_report(struct ag_queue *queue, struct drm_aigpu_queue *request) {
  request->queue = queue->handle;
  request->lane = queue->lane;
  request->capacity = queue->capacity;
  request->state = queue->state;
  request->blocked = queue->blocked;
  request->error = queue->error;
  request->opcode = queue->submitted > queue->completed ? ag_pending(queue)->instruction.opcode : 0;
  request->submitted = queue->submitted;
  request->posted = queue->posted;
  request->completed = queue->completed;
  request->last_serial = queue->last_serial;
  request->attempts = queue->attempts;
  request->read_bytes = queue->read_bytes;
  request->written_bytes = queue->written_bytes;
  request->waits = queue->waits;
  request->misses = queue->misses;
  request->fault_ticket = queue->fault_ticket;
}

static int ag_begin_drain(struct ag_space *space, struct ag_queue *queue) {
  if (!ag_running(queue)) {
    return queue->state == DRM_AIGPU_QUEUE_CLOSED ? 0 : -EPIPE;
  }
  // Draining must not expose an unfinished producer's private staging.
  if (queue->submitted != queue->posted) {
    return -EBUSY;
  }
  if (queue->posted == queue->completed) {
    queue->state = DRM_AIGPU_QUEUE_CLOSED;
    ag_queue_event(space, queue, DRM_AIGPU_EVENT_QUEUE_CLOSED);
  } else {
    queue->state = DRM_AIGPU_QUEUE_DRAINING;
  }
  return 0;
}

static int ag_queue_update(struct ag_space *space, struct ag_queue *queue, __u32 operation) {
  switch (operation) {
  case DRM_AIGPU_QUEUE_GET:
    return 0;
  case DRM_AIGPU_QUEUE_DRAIN:
    return ag_begin_drain(space, queue);
  case DRM_AIGPU_QUEUE_ABORT:
    if (ag_running(queue)) {
      queue->state = DRM_AIGPU_QUEUE_ABORTED;
      queue->blocked = DRM_AIGPU_WAIT_NONE;
      queue->fault_ticket = 0;
      ag_queue_event(space, queue, DRM_AIGPU_EVENT_QUEUE_ABORTED);
    }
    return 0;
  case DRM_AIGPU_QUEUE_DESTROY:
    return ag_running(queue) ? -EBUSY : 0;
  default:
    return -EINVAL;
  }
}

int ag_queue_command(struct ag_file *file, struct drm_aigpu_queue *request) {
  struct ag_space *space;
  struct ag_queue *queue;
  int rc;

  if (request->reserved || request->operation > DRM_AIGPU_QUEUE_DESTROY) {
    return -EINVAL;
  }
  rc = ag_scheduler_open(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (request->operation == DRM_AIGPU_QUEUE_CREATE) {
    rc = ag_queue_create(space, request, &queue);
  } else {
    queue = ag_queue_find(space, request->queue);
    if (!queue) {
      return -ENOENT;
    }
    rc = ag_queue_update(space, queue, request->operation);
  }
  if (rc) {
    return rc;
  }
  ag_queue_report(queue, request);
  if (request->operation == DRM_AIGPU_QUEUE_DESTROY) {
    space->scheduler->queues[queue->lane] = NULL;
    ag_delete(queue);
  }
  return 0;
}

int ag_ticket_result(const struct ag_queue *queue, __u64 sequence) {
  if (!sequence || sequence > queue->submitted) {
    return -ENOENT;
  }
  if (sequence <= queue->completed) {
    return 0;
  }
  if (ag_running(queue)) {
    return -EINPROGRESS;
  }
  if (queue->state == DRM_AIGPU_QUEUE_FAILED && sequence == queue->completed + 1) {
    return queue->error;
  }
  return -ECANCELED;
}

static __u32 ag_entry_state(const struct ag_queue *queue, __u64 sequence, int *error) {
  *error = 0;
  if (sequence <= queue->completed) {
    return DRM_AIGPU_COMMAND_COMPLETE;
  }
  if (!ag_running(queue)) {
    *error = ag_ticket_result(queue, sequence);
    if (queue->state == DRM_AIGPU_QUEUE_FAILED && sequence == queue->completed + 1) {
      return DRM_AIGPU_COMMAND_FAILED;
    }
    return DRM_AIGPU_COMMAND_CANCELED;
  }
  if (sequence <= queue->posted) {
    return DRM_AIGPU_COMMAND_POSTED;
  }
  return DRM_AIGPU_COMMAND_STAGED;
}

int ag_inspect_command(struct ag_file *file, struct drm_aigpu_inspect *request) {
  struct ag_space *space;
  const struct ag_queue *queue;
  const struct ag_entry *entry;
  int rc = ag_scheduler_open(file, request->context, &space);

  if (rc) {
    return rc;
  }
  queue = ag_queue_find(space, request->queue);
  if (!queue || !request->sequence || request->sequence > queue->submitted) {
    return -ENOENT;
  }
  entry = &queue->entries[ag_slot(queue, request->sequence)];
  if (entry->sequence != request->sequence) {
    return -ESTALE;
  }
  request->cookie = entry->cookie;
  request->revision = entry->revision;
  request->arg0 = entry->instruction.arg0;
  request->arg1 = entry->instruction.arg1;
  request->arg2 = entry->instruction.arg2;
  request->opcode = entry->instruction.opcode;
  request->attempts = entry->attempts;
  request->last_serial = entry->last_serial;
  request->observed = entry->observed;
  request->has_observation = entry->has_observation;
  request->state = ag_entry_state(queue, request->sequence, &rc);
  request->error = rc;
  return 0;
}

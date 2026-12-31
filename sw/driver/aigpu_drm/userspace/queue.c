// SPDX-License-Identifier: Apache-2.0
#include "batch.h"
#include "internal.h"

#include <stdbool.h>
#include <stdint.h>

static bool ag_known_opcode(__u32 opcode) {
  return opcode == DRM_AIGPU_CMD_COPY || opcode == DRM_AIGPU_CMD_FENCE
      || opcode == DRM_AIGPU_CMD_SIGNAL || opcode == DRM_AIGPU_CMD_WAIT;
}

static bool ag_consistent(const struct drm_aigpu_queue *queue) {
  __u32 capacity = queue->capacity;
  __u64 expected;
  bool active = queue->state == DRM_AIGPU_QUEUE_OPEN || queue->state == DRM_AIGPU_QUEUE_DRAINING;

  if (!queue->queue || queue->reserved || queue->lane >= DRM_AIGPU_QUEUE_LANES
      || capacity < DRM_AIGPU_QUEUE_MIN || capacity > DRM_AIGPU_QUEUE_MAX
      || (capacity & (capacity - 1)) || queue->state < DRM_AIGPU_QUEUE_OPEN
      || queue->state > DRM_AIGPU_QUEUE_ABORTED || queue->blocked > DRM_AIGPU_WAIT_FAULT) {
    return false;
  }
  if (queue->posted > queue->submitted || queue->completed > queue->posted
      || queue->submitted - queue->completed > capacity || queue->attempts > queue->last_serial
      || (!queue->attempts && queue->last_serial)) {
    return false;
  }
  if (queue->submitted == queue->completed ? queue->opcode != 0 : !ag_known_opcode(queue->opcode)) {
    return false;
  }
  if ((queue->blocked && (!active || queue->completed == queue->posted))
      || (queue->blocked == DRM_AIGPU_WAIT_FAULT) != (queue->fault_ticket != 0)
      || (queue->blocked == DRM_AIGPU_WAIT_VALUE && queue->opcode != DRM_AIGPU_CMD_WAIT)) {
    return false;
  }
  if (queue->state == DRM_AIGPU_QUEUE_CLOSED && queue->completed != queue->submitted) {
    return false;
  }
  if (queue->state == DRM_AIGPU_QUEUE_DRAINING
      && (queue->posted == queue->completed || queue->posted != queue->submitted)) {
    return false;
  }
  if (queue->state == DRM_AIGPU_QUEUE_FAILED) {
    if (queue->error >= 0 || queue->completed == queue->posted) {
      return false;
    }
  } else if (queue->error) {
    return false;
  }
  // One attempt per retired command or retry, plus a terminal error.
  expected = queue->attempts;
  if (queue->waits > expected || queue->misses > expected - queue->waits) {
    return false;
  }
  expected -= queue->waits + queue->misses;
  return expected >= queue->completed
      && expected - queue->completed == (queue->state == DRM_AIGPU_QUEUE_FAILED);
}

static int ag_change_queue(const struct ag_endpoint *endpoint, __u64 context, __u64 queue,
                           __u32 operation, __u32 lane, __u32 capacity,
                           struct drm_aigpu_queue *out) {
  struct drm_aigpu_queue request = {
    .context = context,
    .queue = queue,
    .operation = operation,
    .lane = lane,
    .capacity = capacity,
  };
  int rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_QUEUE, &request, sizeof(request));

  if (rc) {
    return rc;
  }
  if (request.context != context || request.operation != operation || !ag_consistent(&request)) {
    return -EPROTO;
  }
  if (operation == DRM_AIGPU_QUEUE_CREATE) {
    if (request.lane != lane || request.capacity != capacity
        || request.state != DRM_AIGPU_QUEUE_OPEN || request.submitted) {
      return -EPROTO;
    }
  } else if (request.queue != queue) {
    return -EPROTO;
  }
  if (operation == DRM_AIGPU_QUEUE_DRAIN && request.state != DRM_AIGPU_QUEUE_DRAINING
      && request.state != DRM_AIGPU_QUEUE_CLOSED) {
    return -EPROTO;
  }
  if ((operation == DRM_AIGPU_QUEUE_DESTROY || operation == DRM_AIGPU_QUEUE_ABORT)
      && request.state < DRM_AIGPU_QUEUE_CLOSED) {
    return -EPROTO;
  }
  if (out) {
    *out = request;
  }
  return 0;
}

int ag_queue_new(const struct ag_endpoint *endpoint, __u64 context, __u32 lane, __u32 capacity,
                 struct drm_aigpu_queue *out) {
  if (!out) {
    return -EINVAL;
  }
  return ag_change_queue(endpoint, context, 0, DRM_AIGPU_QUEUE_CREATE, lane, capacity, out);
}

int ag_queue_info(const struct ag_endpoint *endpoint, __u64 context, __u64 queue,
                  struct drm_aigpu_queue *out) {
  if (!out) {
    return -EINVAL;
  }
  return ag_change_queue(endpoint, context, queue, DRM_AIGPU_QUEUE_GET, 0, 0, out);
}

int ag_queue_drain(const struct ag_endpoint *endpoint, __u64 context, __u64 queue) {
  return ag_change_queue(endpoint, context, queue, DRM_AIGPU_QUEUE_DRAIN, 0, 0, NULL);
}

int ag_queue_abort(const struct ag_endpoint *endpoint, __u64 context, __u64 queue) {
  return ag_change_queue(endpoint, context, queue, DRM_AIGPU_QUEUE_ABORT, 0, 0, NULL);
}

int ag_queue_delete(const struct ag_endpoint *endpoint, __u64 context, __u64 queue) {
  return ag_change_queue(endpoint, context, queue, DRM_AIGPU_QUEUE_DESTROY, 0, 0, NULL);
}

int ag_submit_batch(const struct ag_endpoint *endpoint, const struct ag_submission *submission,
                    const struct ag_batch *batch, struct ag_ticket *last) {
  struct drm_aigpu_submit request = {0};
  int rc = ag_batch_validate(batch);

  if (rc) {
    return rc;
  }
  if (!submission || !last || !batch->count || !submission->context || !submission->queue
      || !submission->revision || submission->publish < 0 || submission->publish > 1) {
    return -EINVAL;
  }
  if (submission->expected > UINT64_MAX - batch->commands) {
    return -EOVERFLOW;
  }
  request.context = submission->context;
  request.queue = submission->queue;
  request.revision = submission->revision;
  request.expected = submission->expected;
  request.cookie = submission->cookie;
  request.publish = submission->publish;
  request.count = batch->count;
  memcpy(request.lines, batch->lines, sizeof(request.lines));
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_SUBMIT, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != submission->context || request.queue != submission->queue
      || request.revision != submission->revision || request.expected != submission->expected
      || request.cookie != submission->cookie || request.count != batch->count
      || request.publish != (__u32)submission->publish || request.first != submission->expected + 1
      || request.last != submission->expected + batch->commands
      || memcmp(batch->lines, request.lines, sizeof(request.lines))) {
    return -EPROTO;
  }
  last->context = request.context;
  last->queue = request.queue;
  last->sequence = request.last;
  return 0;
}

int ag_ring(const struct ag_endpoint *endpoint, const struct ag_ticket *through, __u64 expected) {
  struct drm_aigpu_doorbell request = {0};
  int rc;

  if (!through) {
    return -EINVAL;
  }
  request.context = through->context;
  request.queue = through->queue;
  request.expected = expected;
  request.through = through->sequence;
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_DOORBELL, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != through->context || request.queue != through->queue
      || request.expected != expected || request.through != through->sequence
      || request.through <= expected) {
    return -EPROTO;
  }
  return 0;
}

static bool ag_plausible_step(const struct drm_aigpu_step *step) {
  __u64 dispatchable = step->ready | step->waiting | step->faulted;
  __u64 serviced = step->serviced;
  __u32 lanes = 0;
  __u64 bound = (__u64)step->moved * DRM_AIGPU_COPY_MAX;

  if (step->reserved || step->attempted > step->budget || step->attempted > step->serial
      || step->moved > step->attempted || step->written_bytes > bound
      || step->read_bytes > bound + (step->attempted - step->moved) * 8) {
    return false;
  }
  if ((step->failed & (dispatchable | step->staged)) || (step->waiting & step->faulted)
      || (step->ready & (step->waiting | step->faulted))) {
    return false;
  }
  while (serviced) {
    ++lanes;
    serviced &= serviced - 1;
  }
  return lanes <= step->attempted && (lanes || !step->attempted);
}

int ag_step(const struct ag_endpoint *endpoint, __u64 context, __u32 budget,
            struct drm_aigpu_step *out) {
  struct drm_aigpu_step request = { .context = context, .budget = budget };
  int rc;

  if (!out || !budget || budget > DRM_AIGPU_STEP_MAX) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_STEP, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != context || request.budget != budget || !ag_plausible_step(&request)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

static bool ag_valid_entry(const struct drm_aigpu_inspect *entry) {
  struct ag_instruction op = {entry->arg0, entry->arg1, entry->arg2, entry->opcode};

  if (!entry->revision || ag_packet_size(&op) < 0 || entry->attempts > entry->last_serial
      || (!entry->attempts && entry->last_serial) || entry->has_observation > 1
      || (!entry->has_observation && entry->observed)
      || (entry->has_observation && (op.opcode != DRM_AIGPU_CMD_WAIT || !entry->attempts))) {
    return false;
  }
  switch (entry->state) {
  case DRM_AIGPU_COMMAND_STAGED:
    return !entry->error && !entry->attempts;
  case DRM_AIGPU_COMMAND_POSTED:
    return !entry->error;
  case DRM_AIGPU_COMMAND_COMPLETE:
    return !entry->error && entry->attempts
        && (op.opcode != DRM_AIGPU_CMD_WAIT || entry->has_observation);
  case DRM_AIGPU_COMMAND_FAILED:
    return entry->error < 0 && entry->attempts;
  case DRM_AIGPU_COMMAND_CANCELED:
    return entry->error == -ECANCELED;
  default:
    return false;
  }
}

int ag_inspect(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket,
               struct drm_aigpu_inspect *out) {
  struct drm_aigpu_inspect request = {0};
  int rc;

  if (!ticket || !out) {
    return -EINVAL;
  }
  request.context = ticket->context;
  request.queue = ticket->queue;
  request.sequence = ticket->sequence;
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_INSPECT, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.context != ticket->context || request.queue != ticket->queue
      || request.sequence != ticket->sequence || !ag_valid_entry(&request)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

int ag_ticket_status(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket) {
  struct drm_aigpu_queue queue;
  int rc;

  if (!ticket) {
    return -EINVAL;
  }
  rc = ag_queue_info(endpoint, ticket->context, ticket->queue, &queue);
  if (rc) {
    return rc;
  }
  if (!ticket->sequence || ticket->sequence > queue.submitted) {
    return -ENOENT;
  }
  if (ticket->sequence <= queue.completed) {
    return 0;
  }
  if (queue.state == DRM_AIGPU_QUEUE_OPEN || queue.state == DRM_AIGPU_QUEUE_DRAINING) {
    return -EINPROGRESS;
  }
  if (queue.state == DRM_AIGPU_QUEUE_FAILED && ticket->sequence == queue.completed + 1) {
    return queue.error;
  }
  return -ECANCELED;
}

int ag_drive(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket, __u32 sweeps,
             struct drm_aigpu_step *last) {
  __u32 i;
  int rc = ag_ticket_status(endpoint, ticket);

  if (rc != -EINPROGRESS) {
    return rc;
  }
  for (i = 0; i < sweeps; ++i) {
    struct drm_aigpu_step step;

    rc = ag_step(endpoint, ticket->context, DRM_AIGPU_STEP_MAX, &step);
    if (rc) {
      return rc;
    }
    if (last) {
      *last = step;
    }
    rc = ag_ticket_status(endpoint, ticket);
    if (rc != -EINPROGRESS || !step.moved) {
      return rc;
    }
  }
  return -ETIMEDOUT;
}

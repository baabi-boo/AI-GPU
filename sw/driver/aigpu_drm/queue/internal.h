/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_QUEUE_INTERNAL_H
#define AIGPU_QUEUE_INTERNAL_H

#include "../memory/memory.h"
#include <aigpu/packet.h>

struct ag_entry {
  struct ag_instruction instruction;
  __u64 sequence;
  __u64 revision;
  __u64 cookie;
  __u64 attempts;
  __u64 last_serial;
  __u64 observed;
  bool has_observation;
};

struct ag_queue {
  __u64 handle;
  __u64 submitted;
  __u64 posted;
  __u64 completed;
  __u64 last_serial;
  __u64 attempts;
  __u64 read_bytes;
  __u64 written_bytes;
  __u64 waits;
  __u64 misses;
  __u64 fault_ticket;
  __u32 lane;
  __u32 capacity;
  __u32 state;
  __u32 blocked;
  int error;
  struct ag_entry entries[];
};

struct ag_scheduler {
  struct ag_queue *queues[DRM_AIGPU_QUEUE_LANES];
  __u64 serial;
  __u32 cursor;
};

static inline __u64 ag_lane_bit(__u32 lane) {
  return 1ULL << lane;
}

static inline __u32 ag_slot(const struct ag_queue *queue, __u64 sequence) {
  return (sequence - 1) & (queue->capacity - 1);
}

static inline bool ag_running(const struct ag_queue *queue) {
  return queue->state == DRM_AIGPU_QUEUE_OPEN || queue->state == DRM_AIGPU_QUEUE_DRAINING;
}

static inline bool ag_posted(const struct ag_queue *queue) {
  return ag_running(queue) && queue->posted > queue->completed;
}

static inline struct ag_entry *ag_pending(struct ag_queue *queue) {
  return &queue->entries[ag_slot(queue, queue->completed + 1)];
}

static inline void ag_queue_event(struct ag_space *space, const struct ag_queue *queue, __u32 type) {
  ag_post(space->file, type, space->context->slice, space->context->handle, queue->handle);
}

void ag_queue_clear(struct ag_space *space);
int ag_scheduler_open(struct ag_file *file, __u64 context, struct ag_space **out);
struct ag_queue *ag_queue_find(const struct ag_space *space, __u64 handle);
int ag_queue_command(struct ag_file *file, struct drm_aigpu_queue *request);
int ag_submit_command(struct ag_file *file, struct drm_aigpu_submit *request);
int ag_doorbell_command(struct ag_file *file, struct drm_aigpu_doorbell *request);
int ag_inspect_command(struct ag_file *file, struct drm_aigpu_inspect *request);
int ag_step_command(struct ag_file *file, struct drm_aigpu_step *request);
int ag_queue_verify(const struct ag_space *space);
int ag_ticket_result(const struct ag_queue *queue, __u64 sequence);
int ag_validate_instruction(const struct ag_space *space, const struct ag_instruction *op);

#endif

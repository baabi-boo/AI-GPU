/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_QUEUE_FIXTURE_H
#define AIGPU_QUEUE_FIXTURE_H

#include "memory_fixture.h"
#include <aigpu/queue.h>

#define BASE 0x100000000ULL

static inline __u64 map_all(struct arena arena, __u32 domain, __u64 bytes) {
  __u64 handle = allocate(arena, domain, bytes);
  __u64 revision = 1;

  CHECK(!apply(arena, &revision, map(BASE, bytes, handle, 0, RW)));
  CHECK(revision == 2);
  return handle;
}

static inline __u64 new_queue(struct arena arena, __u32 lane, __u32 capacity) {
  struct drm_aigpu_queue queue;

  CHECK(!ag_queue_new(&arena.endpoint, arena.context, lane, capacity, &queue));
  CHECK(queue.lane == lane && queue.capacity == capacity && queue.state == DRM_AIGPU_QUEUE_OPEN);
  CHECK(!queue.submitted && !queue.posted && !queue.completed && !queue.attempts && !queue.error);
  return queue.queue;
}

static inline struct drm_aigpu_queue info(struct arena arena, __u64 queue) {
  struct drm_aigpu_queue result;

  CHECK(!ag_queue_info(&arena.endpoint, arena.context, queue, &result));
  CHECK(!ag_mock_audit(arena.device));
  return result;
}

static inline struct ag_ticket post(struct arena arena, __u64 queue, const struct ag_batch *batch,
                                    __u64 revision, __u64 expected, int publish) {
  struct ag_submission submission = {arena.context, queue, revision, expected, ~expected, publish};
  struct ag_ticket ticket;

  CHECK(!ag_submit_batch(&arena.endpoint, &submission, batch, &ticket));
  CHECK(ticket.context == arena.context && ticket.queue == queue);
  CHECK(ticket.sequence == expected + batch->commands);
  return ticket;
}

static inline struct ag_ticket at(struct ag_ticket ticket, __u64 sequence) {
  ticket.sequence = sequence;
  return ticket;
}

static inline struct drm_aigpu_inspect inspect(struct arena arena, struct ag_ticket ticket) {
  struct drm_aigpu_inspect result;

  CHECK(!ag_inspect(&arena.endpoint, &ticket, &result));
  CHECK(result.context == ticket.context && result.queue == ticket.queue);
  CHECK(result.sequence == ticket.sequence);
  return result;
}

static inline struct drm_aigpu_step step(struct arena arena, __u32 budget) {
  struct drm_aigpu_step progress;

  CHECK(!ag_step(&arena.endpoint, arena.context, budget, &progress));
  CHECK(!ag_mock_audit(arena.device));
  return progress;
}

static inline __u64 read_value(struct arena arena, __u64 address) {
  __u8 payload[8];
  __u64 value = 0;
  unsigned int i;

  get(arena, range(0, address, 0), payload, sizeof(payload));
  for (i = 0; i < 8; ++i) {
    value |= (__u64)payload[i] << (8 * i);
  }
  return value;
}

static inline void write_value(struct arena arena, __u64 address, __u64 value) {
  __u8 payload[8];
  unsigned int i;

  for (i = 0; i < 8; ++i) {
    payload[i] = value >> (8 * i);
  }
  put(arena, range(0, address, 0), payload, sizeof(payload));
}

static inline void reset(struct arena arena) {
  struct drm_aigpu_slice request;

  INIT(request);
  request.revision = 1;
  request.operation = DRM_AIGPU_SLICE_RESET;
  CHECK(!CALL(arena.file, SLICE, request));
  CHECK(request.state == DRM_AIGPU_SLICE_FAULTED);
}

#endif

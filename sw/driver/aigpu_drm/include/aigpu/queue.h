/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_QUEUE_CLIENT_H
#define AIGPU_DRM_QUEUE_CLIENT_H

#include <aigpu/memory.h>
#include <aigpu/packet.h>

#ifdef __cplusplus
extern "C" {
#endif

struct ag_batch {
  struct drm_aigpu_line lines[DRM_AIGPU_MAX_LINES];
  __u32 count;
  __u32 commands;
  __u32 offset;
};

struct ag_box {
  __u64 address;
  __u64 row_stride;
  __u64 plane_stride;
};

struct ag_ticket {
  __u64 context;
  __u64 queue;
  __u64 sequence;
};

struct ag_submission {
  __u64 context;
  __u64 queue;
  __u64 revision;
  __u64 expected;
  __u64 cookie;
  int publish;
};

struct ag_batch_cost {
  __u64 read_bytes;
  __u64 written_bytes;
  __u32 wire_bytes;
  __u32 padded_bytes;
  __u32 copies;
  __u32 fences;
  __u32 signals;
  __u32 waits;
};

/// Start with a zeroed batch. All builder operations preserve the entire
/// previous batch on error, including when a multi-packet expansion fails.
int ag_batch_push(struct ag_batch *batch, const struct ag_instruction *instruction);
int ag_batch_get(const struct ag_batch *batch, __u32 index, struct ag_instruction *instruction);
int ag_batch_measure(const struct ag_batch *batch, struct ag_batch_cost *cost);
int ag_batch_signal(struct ag_batch *batch, __u64 address, __u64 value);
int ag_batch_wait(struct ag_batch *batch, __u64 address, __u64 target, __u32 compare);
int ag_batch_fence(struct ag_batch *batch, __u32 scope);

/// Split a long move in memmove order. Multi-command routines require
/// exclusive access to their buffers and no unexpected virtual aliases.
int ag_batch_move(struct ag_batch *batch, __u64 destination, __u64 source, __u64 bytes);
int ag_batch_fill64(struct ag_batch *batch, __u64 address, __u64 value, __u64 bytes);
int ag_batch_blit(struct ag_batch *batch, const struct ag_box *destination,
                  const struct ag_box *source, __u64 row_bytes, __u32 rows, __u32 planes);

int ag_queue_new(const struct ag_endpoint *endpoint, __u64 context, __u32 lane, __u32 capacity,
                 struct drm_aigpu_queue *out);
int ag_queue_info(const struct ag_endpoint *endpoint, __u64 context, __u64 queue,
                  struct drm_aigpu_queue *out);
int ag_queue_drain(const struct ag_endpoint *endpoint, __u64 context, __u64 queue);
int ag_queue_abort(const struct ag_endpoint *endpoint, __u64 context, __u64 queue);
int ag_queue_delete(const struct ag_endpoint *endpoint, __u64 context, __u64 queue);
int ag_submit_batch(const struct ag_endpoint *endpoint, const struct ag_submission *submission,
                    const struct ag_batch *batch, struct ag_ticket *last);
int ag_ring(const struct ag_endpoint *endpoint, const struct ag_ticket *through, __u64 expected);
int ag_step(const struct ag_endpoint *endpoint, __u64 context, __u32 budget,
            struct drm_aigpu_step *out);
int ag_inspect(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket,
               struct drm_aigpu_inspect *out);

/// Success, -EINPROGRESS, a failed command's errno, or -ECANCELED.
/// Uses the contiguous success prefix even if a ring slot was recycled.
int ag_ticket_status(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket);

/// Bound the number of dispatch calls. Return -EINPROGRESS if blocked
/// after one full sweep, and -ETIMEDOUT on an exhausted step budget.
int ag_drive(const struct ag_endpoint *endpoint, const struct ag_ticket *ticket, __u32 sweeps,
             struct drm_aigpu_step *last);

struct ag_mock_executor;

struct ag_executor_stats {
  __u64 sweeps;
  __u64 attempted;
  __u64 completed;
  __u64 sleeps;
  int exited;
  int result;
};

/// At most one background executor per file and context. It pins the
/// file until stopped. Stop joins and consumes the executor on success.
int ag_mock_executor_start(struct ag_mock_file *file, __u64 context, struct ag_mock_executor **out);
int ag_mock_executor_stats(struct ag_mock_executor *executor, struct ag_executor_stats *out);
int ag_mock_executor_stop(struct ag_mock_executor *executor, struct ag_executor_stats *out);

/// Wait for a terminal result without implicitly stepping the queues.
/// A separate thread must drive execution. Timeout zero only polls.
int ag_mock_wait(struct ag_mock_file *file, const struct ag_ticket *ticket, __u32 timeout_ms);

#ifdef __cplusplus
}
#endif
#endif

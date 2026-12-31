/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_QUEUE_H
#define AIGPU_DRM_QUEUE_H

#include <uapi/drm/aigpu_memory.h>

#define DRM_AIGPU_CAP_SOFTWARE_QUEUES (1ULL << 7)
#define DRM_AIGPU_QUEUE_LANES 64U
#define DRM_AIGPU_QUEUE_MIN 4U
#define DRM_AIGPU_QUEUE_MAX 256U
#define DRM_AIGPU_LINE_BYTES 64U
#define DRM_AIGPU_MAX_LINES 16U
#define DRM_AIGPU_STEP_MAX 64U
#define DRM_AIGPU_COPY_MAX 262144U

#define DRM_AIGPU_CMD_COPY 0x03U
#define DRM_AIGPU_CMD_FENCE 0x07U
#define DRM_AIGPU_CMD_SIGNAL 0x08U
#define DRM_AIGPU_CMD_WAIT 0x09U

#define DRM_AIGPU_COMPARE_EQ 0U
#define DRM_AIGPU_COMPARE_GE 1U
#define DRM_AIGPU_COMPARE_GT 2U
#define DRM_AIGPU_COMPARE_NE 3U
#define DRM_AIGPU_FENCE_DMA 1U
#define DRM_AIGPU_FENCE_GPU 2U

#define DRM_AIGPU_QUEUE_CREATE 0U
#define DRM_AIGPU_QUEUE_GET 1U
#define DRM_AIGPU_QUEUE_DRAIN 2U
#define DRM_AIGPU_QUEUE_ABORT 3U
#define DRM_AIGPU_QUEUE_DESTROY 4U

#define DRM_AIGPU_QUEUE_OPEN 1U
#define DRM_AIGPU_QUEUE_DRAINING 2U
#define DRM_AIGPU_QUEUE_CLOSED 3U
#define DRM_AIGPU_QUEUE_FAILED 4U
#define DRM_AIGPU_QUEUE_ABORTED 5U

#define DRM_AIGPU_WAIT_NONE 0U
#define DRM_AIGPU_WAIT_VALUE 1U
#define DRM_AIGPU_WAIT_FAULT 2U

#define DRM_AIGPU_EVENT_QUEUE_IDLE 13U
#define DRM_AIGPU_EVENT_QUEUE_FAILED 14U
#define DRM_AIGPU_EVENT_QUEUE_ABORTED 15U
#define DRM_AIGPU_EVENT_QUEUE_CLOSED 16U
#define DRM_AIGPU_EVENT_QUEUE_BLOCKED 17U

/* A lane is a bit index in the context queue reservation. Capacity
 * is a power of two in commands. A sequence number starts at one and
 * names a command, independent of its line and ring position. */
struct drm_aigpu_queue {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 queue;
  __u32 operation;
  __u32 lane;
  __u32 capacity;
  __u32 reserved;
  /* output */
  __u32 state;
  __u32 blocked;
  __s32 error;
  __u32 opcode;
  __aligned_u64 submitted;
  __aligned_u64 posted;
  __aligned_u64 completed;
  __aligned_u64 last_serial;
  __aligned_u64 attempts;
  __aligned_u64 read_bytes;
  __aligned_u64 written_bytes;
  __aligned_u64 waits;
  __aligned_u64 misses;
  __aligned_u64 fault_ticket;
};

/* Each little-endian line holds complete commands, zero padded.
 * Only the four command types above with zero flags are admissible. */
struct drm_aigpu_line {
  __u8 bytes[DRM_AIGPU_LINE_BYTES];
};

/* Compare the VM revision and old submitted sequence. Setting publish
 * to one rings the doorbell in the same transaction and requires no
 * outstanding unpublished commands. Cookie is opaque to the scheduler. */
struct drm_aigpu_submit {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 queue;
  __aligned_u64 revision;
  __aligned_u64 expected;
  __aligned_u64 cookie;
  __u32 count;
  __u32 publish;
  struct drm_aigpu_line lines[DRM_AIGPU_MAX_LINES];
  /* output */
  __aligned_u64 first;
  __aligned_u64 last;
};

/* Compare the old posted sequence, then publish through the requested
 * sequence, inclusive. Commands at higher sequences stay invisible. */
struct drm_aigpu_doorbell {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 queue;
  __aligned_u64 expected;
  __aligned_u64 through;
};

#define DRM_AIGPU_COMMAND_STAGED 1U
#define DRM_AIGPU_COMMAND_POSTED 2U
#define DRM_AIGPU_COMMAND_COMPLETE 3U
#define DRM_AIGPU_COMMAND_FAILED 4U
#define DRM_AIGPU_COMMAND_CANCELED 5U

/* Immutable packet, last observation and terminal outcome for any
 * sequence whose ring slot has not yet been reused. */
struct drm_aigpu_inspect {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __aligned_u64 queue;
  __aligned_u64 sequence;
  /* output */
  __aligned_u64 cookie;
  __aligned_u64 revision;
  __aligned_u64 arg0;
  __aligned_u64 arg1;
  __aligned_u64 arg2;
  __aligned_u64 attempts;
  __aligned_u64 last_serial;
  __aligned_u64 observed;
  __u32 opcode;
  __u32 state;
  __s32 error;
  __u32 has_observation;
};

/* Attempt up to budget commands in one context. Per-lane masks use
 * physical queue indices. Moved counts successful commands. A failing
 * command is reported on its queue and does not abort other lanes. */
struct drm_aigpu_step {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  __u32 budget;
  __u32 reserved;
  /* output */
  __aligned_u64 serial;
  __aligned_u64 ready;
  __aligned_u64 staged;
  __aligned_u64 waiting;
  __aligned_u64 faulted;
  __aligned_u64 failed;
  __aligned_u64 serviced;
  __aligned_u64 read_bytes;
  __aligned_u64 written_bytes;
  __u32 attempted;
  __u32 moved;
};

#define DRM_AIGPU_QUEUE 0x0c
#define DRM_AIGPU_SUBMIT 0x0d
#define DRM_AIGPU_DOORBELL 0x0e
#define DRM_AIGPU_INSPECT 0x0f
#define DRM_AIGPU_STEP 0x10

#define DRM_IOCTL_AIGPU_QUEUE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_QUEUE, struct drm_aigpu_queue)
#define DRM_IOCTL_AIGPU_SUBMIT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_SUBMIT, struct drm_aigpu_submit)
#define DRM_IOCTL_AIGPU_DOORBELL \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_DOORBELL, struct drm_aigpu_doorbell)
#define DRM_IOCTL_AIGPU_INSPECT \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_INSPECT, struct drm_aigpu_inspect)
#define DRM_IOCTL_AIGPU_STEP \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_STEP, struct drm_aigpu_step)

#endif

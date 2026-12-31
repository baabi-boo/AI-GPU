/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_PACKET_H
#define AIGPU_DRM_PACKET_H

#include <uapi/drm/aigpu_queue.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The decoded fields are native integers. CP arguments on the wire
 * start at byte four and cannot be read through aligned u64 pointers. */
struct ag_instruction {
  __u64 arg0;
  __u64 arg1;
  __u64 arg2;
  __u32 opcode;
};

/// Validate addresses, widths, reserved arguments and command type.
/// Returns the wire size on success and a negative errno on failure.
int ag_packet_size(const struct ag_instruction *instruction);

/// Read a single command at a four-byte boundary, returning its size.
/// Zero denotes an all-zero remainder of the line.
int ag_packet_read(const struct drm_aigpu_line *line, unsigned int offset, struct ag_instruction *out);

/// Write a single command to a zeroed space in a line, returning its size.
/// The line stays unchanged on error.
int ag_packet_write(struct drm_aigpu_line *line, unsigned int offset,
                    const struct ag_instruction *instruction);

#ifdef __cplusplus
}
#endif
#endif

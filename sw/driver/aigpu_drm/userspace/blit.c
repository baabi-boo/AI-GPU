// SPDX-License-Identifier: Apache-2.0
#include "batch.h"

#include <aigpu/service.h>
#include <errno.h>
#include <stdbool.h>

static bool ag_extent(__u64 address, __u64 bytes) {
  return address >= DRM_AIGPU_VA_BEGIN && address < DRM_AIGPU_VA_END && bytes
      && bytes <= DRM_AIGPU_VA_END - address;
}

static int ag_emit_copy(struct ag_batch *batch, __u64 destination, __u64 source, __u64 bytes) {
  const struct ag_instruction op = {destination, source, bytes, DRM_AIGPU_CMD_COPY};

  return ag_append_packet(batch, &op);
}

static int ag_expand_move(struct ag_batch *batch, __u64 destination, __u64 source,
                          __u64 bytes, __u64 limit) {
  bool reverse = destination > source && destination - source < bytes;
  __u64 remaining = bytes;

  while (remaining) {
    __u64 chunk = remaining < limit ? remaining : limit;
    __u64 offset = reverse ? remaining - chunk : bytes - remaining;
    int rc = ag_emit_copy(batch, destination + offset, source + offset, chunk);

    if (rc) {
      return rc;
    }
    remaining -= chunk;
  }
  return 0;
}

static int ag_bounded_move(struct ag_batch *batch, __u64 destination, __u64 source,
                           __u64 bytes, __u64 limit) {
  struct ag_batch trial;
  int rc = ag_batch_validate(batch);

  if (rc) {
    return rc;
  }
  if (!ag_extent(destination, bytes) || !ag_extent(source, bytes)) {
    return -EINVAL;
  }
  trial = *batch;
  rc = ag_expand_move(&trial, destination, source, bytes, limit);
  if (!rc) {
    *batch = trial;
  }
  return rc;
}

int ag_batch_move(struct ag_batch *batch, __u64 destination, __u64 source, __u64 bytes) {
  return ag_bounded_move(batch, destination, source, bytes, DRM_AIGPU_COPY_MAX);
}

int ag_batch_managed_move(struct ag_batch *batch, __u64 destination, __u64 source, __u64 bytes) {
  __u64 limit = (DRM_AIGPU_SERVICE_PAGES / 2 - 1) * DRM_AIGPU_PAGE_BYTES;

  if (!(destination % DRM_AIGPU_PAGE_BYTES) && !(source % DRM_AIGPU_PAGE_BYTES)
      && !(bytes % DRM_AIGPU_PAGE_BYTES)) {
    limit += DRM_AIGPU_PAGE_BYTES;
  }
  return ag_bounded_move(batch, destination, source, bytes, limit);
}

int ag_batch_fill64(struct ag_batch *batch, __u64 address, __u64 value, __u64 bytes) {
  const struct ag_instruction seed = {address, value, 0, DRM_AIGPU_CMD_SIGNAL};
  struct ag_batch trial;
  __u64 initialized = 8;
  int rc = ag_batch_validate(batch);

  if (rc) {
    return rc;
  }
  if (!ag_extent(address, bytes) || ((address | bytes) & 7)) {
    return -EINVAL;
  }
  trial = *batch;
  rc = ag_append_packet(&trial, &seed);
  if (rc) {
    return rc;
  }
  // Each copy reads only the fully initialized prefix. The prefix can
  // double at each step until we reach the per-command transfer limit.
  while (initialized < bytes) {
    __u64 chunk = bytes - initialized;

    if (chunk > initialized) {
      chunk = initialized;
    }
    if (chunk > DRM_AIGPU_COPY_MAX) {
      chunk = DRM_AIGPU_COPY_MAX;
    }
    rc = ag_emit_copy(&trial, address + initialized, address, chunk);
    if (rc) {
      return rc;
    }
    initialized += chunk;
  }
  *batch = trial;
  return 0;
}

static int ag_box_end(const struct ag_box *box, __u64 row_bytes, __u32 rows,
                      __u32 planes, __u64 *out) {
  __u64 end;

  if (!box || !rows || !planes || !ag_extent(box->address, row_bytes)) {
    return -EINVAL;
  }
  end = box->address + row_bytes;
  if (rows > 1) {
    if (box->row_stride < row_bytes || box->row_stride > (DRM_AIGPU_VA_END - end) / (rows - 1)) {
      return -EINVAL;
    }
    end += box->row_stride * (rows - 1);
  }
  if (planes > 1) {
    if (box->plane_stride < end - box->address
        || box->plane_stride > (DRM_AIGPU_VA_END - end) / (planes - 1)) {
      return -EINVAL;
    }
    end += box->plane_stride * (planes - 1);
  }
  *out = end;
  return 0;
}

static int ag_emit_box(struct ag_batch *batch, const struct ag_box *destination,
                       const struct ag_box *source, __u64 row_bytes, __u32 rows, __u32 planes) {
  __u32 z;

  if (rows == 1 || (source->row_stride == row_bytes && destination->row_stride == row_bytes)) {
    row_bytes *= rows;
    rows = 1;
    if (source->plane_stride == row_bytes && destination->plane_stride == row_bytes) {
      row_bytes *= planes;
      planes = 1;
    }
  }
  for (z = 0; z < planes; ++z) {
    __u64 from = source->address + z * source->plane_stride;
    __u64 to = destination->address + z * destination->plane_stride;
    __u32 y;

    for (y = 0; y < rows; ++y) {
      int rc = ag_expand_move(batch, to + y * destination->row_stride,
                              from + y * source->row_stride, row_bytes, DRM_AIGPU_COPY_MAX);

      if (rc) {
        return rc;
      }
    }
  }
  return 0;
}

int ag_batch_blit(struct ag_batch *batch, const struct ag_box *destination,
                  const struct ag_box *source, __u64 row_bytes, __u32 rows, __u32 planes) {
  struct ag_batch trial;
  __u64 from_end, to_end;
  int rc = ag_batch_validate(batch);

  if (rc) {
    return rc;
  }
  rc = ag_box_end(source, row_bytes, rows, planes, &from_end);
  if (rc) {
    return rc;
  }
  rc = ag_box_end(destination, row_bytes, rows, planes, &to_end);
  if (rc) {
    return rc;
  }
  if (destination->address < from_end && source->address < to_end) {
    return -EINVAL;
  }
  trial = *batch;
  rc = ag_emit_box(&trial, destination, source, row_bytes, rows, planes);
  if (!rc) {
    *batch = trial;
  }
  return rc;
}

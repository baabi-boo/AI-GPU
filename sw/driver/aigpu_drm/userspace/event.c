// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

int ag_events_read(const struct ag_endpoint *endpoint, __u64 after, struct ag_event_batch *out) {
  struct ag_event_batch result = { .cursor = after };
  __u64 boundary = 0;

  if (!out) {
    return -EINVAL;
  }
  while (result.count < DRM_AIGPU_EVENT_DEPTH) {
    struct drm_aigpu_event event = {0};
    int rc;

    event.operation = DRM_AIGPU_EVENT_READ;
    event.cursor = result.cursor;
    rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_EVENT, &event, sizeof(event));
    if (rc == -EAGAIN && !result.count) {
      break;
    }
    if (rc) {
      return rc;
    }
    if (event.cursor != result.cursor || event.sequence <= result.cursor || event.sequence > event.latest
        || event.skipped != event.sequence - 1 - result.cursor || event.latest < boundary) {
      return -EPROTO;
    }
    if (!result.count) {
      boundary = event.latest;
    }
    if (event.sequence > boundary) {
      /* The caller's next read starts at the boundary and reports any
       * further loss. Records arriving after this batch belong there. */
      result.skipped += boundary - result.cursor;
      result.cursor = boundary;
      break;
    }
    result.records[result.count++] = event;
    result.skipped += event.skipped;
    result.cursor = event.sequence;
    if (result.cursor == boundary) {
      break;
    }
  }
  *out = result;
  return 0;
}

int ag_events_ack(const struct ag_endpoint *endpoint, __u64 cursor) {
  struct drm_aigpu_event event = {0};

  event.operation = DRM_AIGPU_EVENT_ACK;
  event.cursor = cursor;
  return ag_submit(endpoint, DRM_IOCTL_AIGPU_EVENT, &event, sizeof(event));
}

/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_CONTROL_INTERNAL_H
#define AIGPU_CONTROL_INTERNAL_H

#include <aigpu/control.h>
#include <errno.h>
#include <string.h>

#define AG_ATTEMPTS 8U

static inline int ag_submit(const struct ag_endpoint *endpoint, unsigned int command,
                            void *payload, size_t bytes) {
  struct drm_aigpu_header *header = payload;
  int rc;

  if (!endpoint || !endpoint->request) {
    return -EINVAL;
  }
  header->size = bytes;
  header->version = DRM_AIGPU_VERSION;
  rc = endpoint->request(endpoint->opaque, command, payload, bytes);
  if (rc < 0) {
    return rc;
  }
  if (rc || header->size != bytes || header->version != DRM_AIGPU_VERSION
      || header->flags || header->reserved) {
    return -EPROTO;
  }
  return 0;
}

#endif

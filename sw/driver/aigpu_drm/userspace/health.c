// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "health.h"

#include <stdint.h>

int ag_health_read(const struct ag_endpoint *endpoint, struct drm_aigpu_health *out) {
  struct drm_aigpu_health request = {0};
  int rc;

  if (!out) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_HEALTH, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (ag_validate_health(&request, NULL)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

int ag_validate_log(const struct drm_aigpu_limits *limits, const struct drm_aigpu_health_log *response) {
  const struct drm_aigpu_observation *record = &response->record;

  if (response->header.version != DRM_AIGPU_VERSION || response->header.size != sizeof(*response)
      || response->header.flags || response->header.reserved || record->ticket <= response->cursor
      || record->ticket > response->latest || response->skipped != record->ticket - response->cursor - 1
      || response->latest - record->ticket >= DRM_AIGPU_HEALTH_DEPTH
      || (response->skipped && response->latest - record->ticket != DRM_AIGPU_HEALTH_DEPTH - 1)
      || ag_validate_observation(limits, NULL, record)) {
    return -EPROTO;
  }
  return 0;
}

int ag_health_next(const struct ag_endpoint *endpoint, const struct drm_aigpu_limits *limits,
                   __u64 cursor, struct drm_aigpu_health_log *out) {
  struct drm_aigpu_health_log request = { .cursor = cursor };
  int rc;

  if (!out || ag_validate_limits(limits)) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_HEALTH_LOG, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.cursor != cursor || ag_validate_log(limits, &request)) {
    return -EPROTO;
  }
  *out = request;
  return 0;
}

int ag_recover(const struct ag_endpoint *endpoint, const struct drm_aigpu_health *snapshot,
               const struct drm_aigpu_quarantine *clear, __u64 *generation) {
  struct drm_aigpu_recover request = {0};
  int rc;

  if (!snapshot || !clear || ag_validate_health(snapshot, NULL)) {
    return -EINVAL;
  }
  request.revision = snapshot->revision;
  request.generation = snapshot->generation;
  request.clear = *clear;
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_RECOVER, &request, sizeof(request));
  if (rc) {
    return rc;
  }
  if (request.revision != snapshot->revision || snapshot->generation == UINT64_MAX
      || request.generation != snapshot->generation + 1 || memcmp(&request.clear, clear, sizeof(*clear))) {
    return -EPROTO;
  }
  if (generation) {
    *generation = request.generation;
  }
  return 0;
}

/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_HEALTH_INTERNAL_H
#define AIGPU_HEALTH_INTERNAL_H

#include "../common/internal.h"
#include <aigpu/sensor.h>

static inline __u32 ag_record_slot(__u64 ticket) {
  return (ticket - 1) % DRM_AIGPU_HEALTH_DEPTH;
}

static inline bool ag_has_health(const struct ag_device *device) {
  return (device->capabilities & DRM_AIGPU_CAP_HEALTH) != 0;
}

static inline bool ag_quarantined(const struct drm_aigpu_quarantine *mask,
                                  const struct drm_aigpu_resources *resources) {
  return mask->global || (mask->clusters & resources->clusters)
      || (mask->cache_banks & resources->cache_banks) || (mask->channels & resources->channels);
}

static inline bool ag_restricted(const struct ag_device *device,
                                 const struct drm_aigpu_resources *resources) {
  return ag_has_health(device) && ag_quarantined(&device->health.status.quarantined, resources);
}

int ag_health_enable(struct ag_device *device, const struct drm_aigpu_limits *limits);
int ag_health_update(struct ag_device *device, const struct drm_aigpu_sample *sample);
int ag_health_error(struct ag_device *device, int error);
void ag_health_notify(struct ag_device *device, __u32 event);
__u32 ag_isolate(struct ag_device *device);
int ag_health_query(struct ag_file *file, struct drm_aigpu_health *request);
int ag_health_history(struct ag_file *file, struct drm_aigpu_health_log *request);
int ag_health_recover(struct ag_file *file, struct drm_aigpu_recover *request);
int ag_health_verify(const struct ag_device *device);

#endif

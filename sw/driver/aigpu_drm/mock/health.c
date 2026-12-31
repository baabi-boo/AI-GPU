// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../health/internal.h"
#include <aigpu/health.h>

int ag_mock_health_enable(struct ag_mock_device *device, const struct drm_aigpu_limits *limits) {
  int rc;

  if (!device || !limits) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  rc = ag_health_enable(&device->core, limits);
  pthread_mutex_unlock(&device->lock);
  return rc;
}

int ag_mock_health_publish(struct ag_mock_device *device, const struct drm_aigpu_sample *sample) {
  int rc;

  if (!device || !sample) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  rc = ag_health_update(&device->core, sample);
  if (!rc) {
    pthread_cond_broadcast(&device->changed);
  }
  pthread_mutex_unlock(&device->lock);
  return rc;
}

int ag_mock_health_capture(struct ag_mock_device *device, const struct ag_sensor_reader *reader) {
  struct drm_aigpu_sample sample;
  int rc;

  if (!device || !reader || !reader->read32) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  if (device->core.removed || !ag_has_health(&device->core)) {
    rc = device->core.removed ? -ENODEV : -EOPNOTSUPP;
    pthread_mutex_unlock(&device->lock);
    return rc;
  }
  pthread_mutex_unlock(&device->lock);

  // External reader callbacks do not run while holding a device lock.
  rc = ag_read_sample(reader, &sample);
  pthread_mutex_lock(&device->lock);
  if (!rc) {
    rc = ag_health_update(&device->core, &sample);
  }
  if (rc) {
    rc = ag_health_error(&device->core, rc);
  }
  pthread_cond_broadcast(&device->changed);
  pthread_mutex_unlock(&device->lock);
  return rc;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"
#include "../health/internal.h"

#include <linux/io.h>

static int ag_mmio_read(void *opaque, __u32 offset, __u32 *value) {
  struct ag_kernel *kernel = opaque;

  if (offset < AG_SENSOR_BASE || offset >= AG_SENSOR_END || (offset & 3)) {
    return -EINVAL;
  }
  *value = ioread32(kernel->control + offset);
  return 0;
}

void ag_kernel_sample(struct ag_kernel *kernel) {
  const struct ag_sensor_reader reader = {kernel, ag_mmio_read};
  struct drm_aigpu_sample sample;
  int rc = ag_read_sample(&reader, &sample);

  if (!rc) {
    rc = ag_health_update(&kernel->core, &sample);
  }
  if (rc) {
    ag_health_error(&kernel->core, rc);
  }
}

int ag_kernel_detect_health(struct ag_kernel *kernel) {
  const struct ag_sensor_reader reader = {kernel, ag_mmio_read};
  struct drm_aigpu_limits limits;
  int rc;

  BUILD_BUG_ON(AG_SENSOR_END > AG_CONTROL_BYTES);
  rc = ag_read_limits(&reader, &limits);
  if (rc == -EOPNOTSUPP) {
    return 0;
  }
  if (rc) {
    return rc;
  }
  rc = ag_health_enable(&kernel->core, &limits);
  if (rc) {
    return rc;
  }
  // No interrupt handler or client can access this device during
  // descriptor setup. Later captures run under the device mutex.
  ag_kernel_sample(kernel);
  return 0;
}

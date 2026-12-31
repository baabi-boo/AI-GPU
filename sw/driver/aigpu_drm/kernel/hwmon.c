// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"
#include <aigpu/sensor.h>

#include <linux/hwmon.h>

#if IS_REACHABLE(CONFIG_HWMON)
static u32 ag_channel(enum hwmon_sensor_types type, int channel) {
  if (type == hwmon_temp && channel >= 0 && channel < DRM_AIGPU_THERMOMETERS) {
    return 1U << channel;
  }
  if (channel != 0) {
    return 0;
  }
  switch (type) {
  case hwmon_power:
    return DRM_AIGPU_SENSOR_POWER;
  case hwmon_fan:
    return DRM_AIGPU_SENSOR_FAN;
  case hwmon_in:
    return DRM_AIGPU_SENSOR_VCORE;
  default:
    return 0;
  }
}

static int ag_temperature_reading(u32 attr, enum ag_reading *reading) {
  switch (attr) {
  case hwmon_temp_input:
    *reading = AG_READING_INPUT;
    break;
  case hwmon_temp_max:
    *reading = AG_READING_MAX;
    break;
  case hwmon_temp_max_hyst:
    *reading = AG_READING_MAX_CLEAR;
    break;
  case hwmon_temp_max_alarm:
    *reading = AG_READING_MAX_ALARM;
    break;
  case hwmon_temp_crit:
    *reading = AG_READING_CRITICAL;
    break;
  case hwmon_temp_crit_hyst:
    *reading = AG_READING_CRITICAL_CLEAR;
    break;
  case hwmon_temp_crit_alarm:
    *reading = AG_READING_CRITICAL_ALARM;
    break;
  default:
    return -EOPNOTSUPP;
  }
  return 0;
}

static int ag_hwmon_reading(enum hwmon_sensor_types type, u32 attr, enum ag_reading *reading) {
  if (type == hwmon_temp) {
    return ag_temperature_reading(attr, reading);
  }
  if ((type == hwmon_fan && attr == hwmon_fan_input)
      || (type == hwmon_in && attr == hwmon_in_input)
      || (type == hwmon_power && attr == hwmon_power_input)) {
    *reading = AG_READING_INPUT;
    return 0;
  }
  if (type == hwmon_power && attr == hwmon_power_max) {
    *reading = AG_READING_MAX;
    return 0;
  }
  if (type == hwmon_power && attr == hwmon_power_max_alarm) {
    *reading = AG_READING_MAX_ALARM;
    return 0;
  }
  return -EOPNOTSUPP;
}

static umode_t ag_hwmon_visible(const void *data, enum hwmon_sensor_types type,
                                u32 attr, int channel) {
  const struct ag_kernel *kernel = data;
  u32 supported = kernel->core.health.status.limits.sensors;

  return (supported & ag_channel(type, channel)) ? 0444 : 0;
}

static int ag_hwmon_read(struct device *dev, enum hwmon_sensor_types type,
                         u32 attr, int channel, long *val) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  u32 sensor = ag_channel(type, channel);
  enum ag_reading reading;
  s64 value;
  int rc;

  rc = ag_hwmon_reading(type, attr, &reading);
  if (rc) {
    return rc;
  }
  mutex_lock(&kernel->lock);
  if (kernel->core.removed) {
    rc = -ENODEV;
  } else {
    rc = ag_sensor_value(&kernel->core.health.status, sensor, reading, &value);
  }
  mutex_unlock(&kernel->lock);
  if (!rc) {
    // Sensor ranges fit a signed long on both ILP32 and LP64.
    *val = value;
  }
  return rc;
}

static int ag_hwmon_label(struct device *dev, enum hwmon_sensor_types type,
                          u32 attr, int channel, const char **str) {
  const char *label = ag_sensor_label(ag_channel(type, channel));

  if (!label) {
    return -EOPNOTSUPP;
  }
  *str = label;
  return 0;
}

static const struct hwmon_ops ag_hwmon_ops = {
  .is_visible = ag_hwmon_visible,
  .read = ag_hwmon_read,
  .read_string = ag_hwmon_label,
};

#define AG_TEMP_FIELDS (HWMON_T_INPUT | HWMON_T_LABEL | HWMON_T_MAX | HWMON_T_MAX_HYST \
                        | HWMON_T_MAX_ALARM | HWMON_T_CRIT | HWMON_T_CRIT_HYST | HWMON_T_CRIT_ALARM)

static const struct hwmon_channel_info * const ag_hwmon_channels[] = {
  HWMON_CHANNEL_INFO(temp, AG_TEMP_FIELDS, AG_TEMP_FIELDS, AG_TEMP_FIELDS, AG_TEMP_FIELDS),
  HWMON_CHANNEL_INFO(power, HWMON_P_INPUT | HWMON_P_LABEL | HWMON_P_MAX | HWMON_P_MAX_ALARM),
  HWMON_CHANNEL_INFO(in, HWMON_I_INPUT | HWMON_I_LABEL),
  HWMON_CHANNEL_INFO(fan, HWMON_F_INPUT | HWMON_F_LABEL),
  NULL,
};

static const struct hwmon_chip_info ag_chip_info = {
  .ops = &ag_hwmon_ops,
  .info = ag_hwmon_channels,
};

int ag_register_hwmon(struct pci_dev *pci) {
  struct ag_kernel *kernel = pci_get_drvdata(pci);
  struct device *dev;

  if (!(kernel->core.health.status.limits.sensors & ~DRM_AIGPU_SENSOR_CLOCK)) {
    return 0;
  }
  dev = devm_hwmon_device_register_with_info(&pci->dev, "aigpu", kernel, &ag_chip_info, NULL);
  return PTR_ERR_OR_ZERO(dev);
}
#else
int ag_register_hwmon(struct pci_dev *pci) {
  return 0;
}
#endif

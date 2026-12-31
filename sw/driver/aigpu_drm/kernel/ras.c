// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"
#include <aigpu/sensor.h>

#include <linux/device.h>
#include <linux/hwmon-sysfs.h>

enum ag_ras_field {
  AG_RAS_STATUS,
  AG_RAS_REVISION,
  AG_RAS_SAMPLES,
  AG_RAS_SOURCE_GAPS,
  AG_RAS_READ_ERRORS,
  AG_RAS_TIMESTAMP,
  AG_RAS_CORRECTED,
  AG_RAS_UNCORRECTABLE,
  AG_RAS_POISON,
  AG_RAS_SCRUBBED,
  AG_RAS_CLUSTERS,
  AG_RAS_BANKS,
  AG_RAS_CHANNELS,
  AG_RAS_GLOBAL,
  AG_RAS_RECOVERIES,
  AG_RAS_CLOCK,
};

static ssize_t ag_ras_stat(const struct drm_aigpu_health *health, enum ag_ras_field field, char *page) {
  const struct drm_aigpu_observation *last = &health->last;
  s64 khz;
  int rc;

  switch (field) {
  case AG_RAS_STATUS:
    return sysfs_emit(page, "%d\n", health->source_status);
  case AG_RAS_REVISION:
    return sysfs_emit(page, "%llu\n", health->generation);
  case AG_RAS_SAMPLES:
    return sysfs_emit(page, "%llu\n", last->ticket);
  case AG_RAS_SOURCE_GAPS:
    return sysfs_emit(page, "%llu\n", last->sample.sequence - last->ticket);
  case AG_RAS_READ_ERRORS:
    return sysfs_emit(page, "%llu\n", health->read_errors);
  case AG_RAS_TIMESTAMP:
    return last->ticket ? sysfs_emit(page, "%llu\n", last->sample.timestamp_ns) : -ENODATA;
  case AG_RAS_CORRECTED:
    return sysfs_emit(page, "%llu\n", health->corrected);
  case AG_RAS_UNCORRECTABLE:
    return sysfs_emit(page, "%llu\n", health->uncorrectable);
  case AG_RAS_POISON:
    return sysfs_emit(page, "%llu\n", health->poisoned);
  case AG_RAS_SCRUBBED:
    return sysfs_emit(page, "%llu\n", health->scrubbed);
  case AG_RAS_CLUSTERS:
    return sysfs_emit(page, "0x%016llx\n", health->quarantined.clusters);
  case AG_RAS_BANKS:
    return sysfs_emit(page, "0x%016llx\n", health->quarantined.cache_banks);
  case AG_RAS_CHANNELS:
    return sysfs_emit(page, "0x%016llx\n", health->quarantined.channels);
  case AG_RAS_GLOBAL:
    return sysfs_emit(page, "0x%08x\n", health->quarantined.global);
  case AG_RAS_RECOVERIES:
    return sysfs_emit(page, "%llu\n", health->recoveries);
  case AG_RAS_CLOCK:
    rc = ag_sensor_value(health, DRM_AIGPU_SENSOR_CLOCK, AG_READING_INPUT, &khz);
    return rc ? rc : sysfs_emit(page, "%lld\n", khz);
  default:
    return -EOPNOTSUPP;
  }
}

static ssize_t ag_ras_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  enum ag_ras_field field = to_sensor_dev_attr(attr)->index;
  const struct drm_aigpu_health *status = &kernel->core.health.status;
  ssize_t rc;

  if (!capable(CAP_SYS_ADMIN)) {
    return -EPERM;
  }
  mutex_lock(&kernel->lock);
  if (kernel->core.removed) {
    rc = -ENODEV;
  } else if (field >= AG_RAS_CORRECTED && field <= AG_RAS_SCRUBBED
             && (!(status->limits.features & DRM_AIGPU_HEALTH_ECC) || !status->last.ticket)) {
    rc = -ENODATA;
  } else {
    rc = ag_ras_stat(status, field, page);
  }
  mutex_unlock(&kernel->lock);
  return rc;
}

static SENSOR_DEVICE_ATTR(source_status, 0400, ag_ras_show, NULL, AG_RAS_STATUS);
static SENSOR_DEVICE_ATTR(generation, 0400, ag_ras_show, NULL, AG_RAS_REVISION);
static SENSOR_DEVICE_ATTR(samples, 0400, ag_ras_show, NULL, AG_RAS_SAMPLES);
static SENSOR_DEVICE_ATTR(missing, 0400, ag_ras_show, NULL, AG_RAS_SOURCE_GAPS);
static SENSOR_DEVICE_ATTR(read_errors, 0400, ag_ras_show, NULL, AG_RAS_READ_ERRORS);
static SENSOR_DEVICE_ATTR(timestamp_ns, 0400, ag_ras_show, NULL, AG_RAS_TIMESTAMP);
static SENSOR_DEVICE_ATTR(corrected, 0400, ag_ras_show, NULL, AG_RAS_CORRECTED);
static SENSOR_DEVICE_ATTR(uncorrectable, 0400, ag_ras_show, NULL, AG_RAS_UNCORRECTABLE);
static SENSOR_DEVICE_ATTR(poisoned, 0400, ag_ras_show, NULL, AG_RAS_POISON);
static SENSOR_DEVICE_ATTR(scrubbed, 0400, ag_ras_show, NULL, AG_RAS_SCRUBBED);
static SENSOR_DEVICE_ATTR(quarantined_clusters, 0400, ag_ras_show, NULL, AG_RAS_CLUSTERS);
static SENSOR_DEVICE_ATTR(quarantined_banks, 0400, ag_ras_show, NULL, AG_RAS_BANKS);
static SENSOR_DEVICE_ATTR(quarantined_channels, 0400, ag_ras_show, NULL, AG_RAS_CHANNELS);
static SENSOR_DEVICE_ATTR(quarantined_global, 0400, ag_ras_show, NULL, AG_RAS_GLOBAL);
static SENSOR_DEVICE_ATTR(recoveries, 0400, ag_ras_show, NULL, AG_RAS_RECOVERIES);
static SENSOR_DEVICE_ATTR(core_khz, 0400, ag_ras_show, NULL, AG_RAS_CLOCK);

static struct attribute *ag_ras_attributes[] = {
  &sensor_dev_attr_source_status.dev_attr.attr,
  &sensor_dev_attr_generation.dev_attr.attr,
  &sensor_dev_attr_samples.dev_attr.attr,
  &sensor_dev_attr_missing.dev_attr.attr,
  &sensor_dev_attr_read_errors.dev_attr.attr,
  &sensor_dev_attr_timestamp_ns.dev_attr.attr,
  &sensor_dev_attr_corrected.dev_attr.attr,
  &sensor_dev_attr_uncorrectable.dev_attr.attr,
  &sensor_dev_attr_poisoned.dev_attr.attr,
  &sensor_dev_attr_scrubbed.dev_attr.attr,
  &sensor_dev_attr_quarantined_clusters.dev_attr.attr,
  &sensor_dev_attr_quarantined_banks.dev_attr.attr,
  &sensor_dev_attr_quarantined_channels.dev_attr.attr,
  &sensor_dev_attr_quarantined_global.dev_attr.attr,
  &sensor_dev_attr_recoveries.dev_attr.attr,
  &sensor_dev_attr_core_khz.dev_attr.attr,
  NULL,
};

static const struct attribute_group ag_ras_group = {
  .name = "aigpu_ras",
  .attrs = ag_ras_attributes,
};

int ag_register_ras(struct pci_dev *pci) {
  return devm_device_add_group(&pci->dev, &ag_ras_group);
}

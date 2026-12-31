// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"

#include <linux/device.h>
#include <linux/sysfs.h>

static ssize_t link_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  const struct drm_aigpu_link *link = &kernel->core.inventory.link;

  return sysfs_emit(page, "gen%u x%u\n", link->generation, link->width);
}

static ssize_t active_vectors_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);

  return sysfs_emit(page, "%u\n", kernel->core.inventory.link.active_vectors);
}

static ssize_t layout_revision_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  u64 revision;

  mutex_lock(&kernel->lock);
  revision = kernel->core.revision;
  mutex_unlock(&kernel->lock);
  return sysfs_emit(page, "%llu\n", revision);
}

static ssize_t slice_count_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  u32 count;

  mutex_lock(&kernel->lock);
  count = kernel->core.slice_count;
  mutex_unlock(&kernel->lock);
  return sysfs_emit(page, "%u\n", count);
}

static ssize_t accounting_show(struct device *dev, struct device_attribute *attr, char *page) {
  struct ag_kernel *kernel = dev_get_drvdata(dev);
  int rc;

  if (!capable(CAP_SYS_ADMIN)) {
    return -EPERM;
  }
  mutex_lock(&kernel->lock);
  rc = ag_check(&kernel->core);
  mutex_unlock(&kernel->lock);
  if (rc) {
    return rc;
  }
  return sysfs_emit(page, "consistent\n");
}

static DEVICE_ATTR_RO(link);
static DEVICE_ATTR_RO(active_vectors);
static DEVICE_ATTR_RO(layout_revision);
static DEVICE_ATTR_RO(slice_count);
static DEVICE_ATTR_RO(accounting);

static struct attribute *ag_attributes[] = {
  &dev_attr_link.attr,
  &dev_attr_active_vectors.attr,
  &dev_attr_layout_revision.attr,
  &dev_attr_slice_count.attr,
  &dev_attr_accounting.attr,
  NULL,
};

static const struct attribute_group ag_group = {
  .name = "aigpu",
  .attrs = ag_attributes,
};

int ag_register_attributes(struct pci_dev *pci) {
  return devm_device_add_group(&pci->dev, &ag_group);
}

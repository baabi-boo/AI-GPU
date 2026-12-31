// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"

#include <linux/io.h>
#include <linux/module.h>
#include <linux/unaligned.h>

static int ag_read_endpoint(struct pci_dev *pci, struct ag_pci_inventory *inventory,
                            void __iomem **control) {
  struct ag_pci_image image = {0};
  void __iomem *bar;
  u32 offset;
  int rc;

  for (offset = 0; offset < AG_PCI_CONFIG_BYTES; offset += 4) {
    u32 value;

    rc = pci_read_config_dword(pci, offset, &value);
    if (rc != PCIBIOS_SUCCESSFUL) {
      return pcibios_err_to_errno(rc);
    }
    put_unaligned_le32(value, image.config + offset);
  }
  for (offset = 0; offset < AG_PCI_BARS; ++offset) {
    image.bar_bytes[offset] = pci_resource_len(pci, offset);
  }
  if (!(pci_resource_flags(pci, 0) & IORESOURCE_MEM)
      || (pci_resource_flags(pci, 0) & IORESOURCE_PREFETCH)
      || image.bar_bytes[0] < AG_CONTROL_BYTES) {
    return -ENODEV;
  }
  rc = pcim_request_all_regions(pci, "aigpu_drm");
  if (rc) {
    return rc;
  }
  bar = pcim_iomap(pci, 0, AG_CONTROL_BYTES);
  if (!bar) {
    return -ENOMEM;
  }
  for (offset = 0; offset < AG_IDENTITY_BYTES; offset += 4) {
    put_unaligned_le32(ioread32(bar + offset), image.identity + offset);
  }
  *control = bar;
  return ag_pci_decode(&image, inventory);
}

static int ag_pci_probe(struct pci_dev *pci, const struct pci_device_id *id) {
  struct ag_pci_inventory inventory;
  struct ag_kernel *kernel;
  void __iomem *control;
  int rc;

  /* An assigned, qualified device ID carrying this contract is required.
   * Synthetic userspace IDs and unqualified dynamic matches are rejected. */
  if (!id || id->driver_data != AG_PCI_MAGIC || pci->vendor != id->vendor
      || pci->device != id->device || pci->class != AG_PCI_CLASS || !pci_is_pcie(pci)) {
    return -ENODEV;
  }
  rc = pcim_enable_device(pci);
  if (rc) {
    return rc;
  }
  rc = ag_read_endpoint(pci, &inventory, &control);
  if (rc) {
    return rc;
  }
  kernel = devm_drm_dev_alloc(&pci->dev, &ag_driver, struct ag_kernel, drm);
  if (IS_ERR(kernel)) {
    return PTR_ERR(kernel);
  }
  kernel->control = control;
  mutex_init(&kernel->lock);
  init_waitqueue_head(&kernel->events);
  pci_set_drvdata(pci, kernel);

  rc = ag_setup_interrupts(pci, kernel, &inventory);
  if (rc) {
    return rc;
  }
  rc = ag_register_attributes(pci);
  if (rc) {
    return rc;
  }
  if (kernel->core.capabilities & DRM_AIGPU_CAP_HEALTH) {
    rc = ag_register_ras(pci);
    if (rc) {
      return rc;
    }
    rc = ag_register_hwmon(pci);
    if (rc) {
      return rc;
    }
  }
  return drm_dev_register(&kernel->drm, 0);
}

static void ag_pci_remove(struct pci_dev *pci) {
  struct ag_kernel *kernel = pci_get_drvdata(pci);

  drm_dev_unplug(&kernel->drm);
  mutex_lock(&kernel->lock);
  ag_unplug(&kernel->core);
  mutex_unlock(&kernel->lock);
  wake_up_all(&kernel->events);
}

/* No production PCI identifiers have been assigned. */
static const struct pci_device_id ag_ids[] = {
  { 0 }
};

static struct pci_driver ag_pci_driver = {
  .name = "aigpu_drm",
  .id_table = ag_ids,
  .probe = ag_pci_probe,
  .remove = ag_pci_remove,
};

module_pci_driver(ag_pci_driver);

MODULE_DESCRIPTION("AI-GPU B2 experimental DRM control plane");
MODULE_LICENSE("GPL");

/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_KERNEL_DEVICE_H
#define AIGPU_KERNEL_DEVICE_H

#include <linux/mutex.h>
#include <linux/pci.h>
#include <linux/wait.h>
#include <drm/drm_device.h>
#include <drm/drm_drv.h>

#include "../common/internal.h"

struct ag_irq {
  struct ag_kernel *kernel;
  u32 vector;
};

struct ag_kernel {
  struct drm_device drm;
  struct ag_device core;
  struct mutex lock;
  wait_queue_head_t events;
  struct ag_irq interrupts[AG_MAX_VECTORS];
};

static inline struct ag_kernel *ag_kernel_device(struct drm_device *drm) {
  return container_of(drm, struct ag_kernel, drm);
}

extern const struct drm_driver ag_driver;

int ag_setup_interrupts(struct pci_dev *pci, struct ag_kernel *kernel,
                        const struct ag_pci_inventory *inventory);
int ag_register_attributes(struct pci_dev *pci);

#endif

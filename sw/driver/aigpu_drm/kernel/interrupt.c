// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"

#include <linux/interrupt.h>
#include <uapi/drm/aigpu_queue.h>

static irqreturn_t ag_threaded_interrupt(int irq, void *data) {
  struct ag_irq *handler = data;
  struct ag_kernel *kernel = handler->kernel;
  int rc;

  mutex_lock(&kernel->lock);
  rc = ag_interrupt(&kernel->core, handler->vector);
  if (!rc && (kernel->core.capabilities & DRM_AIGPU_CAP_HEALTH)) {
    ag_kernel_sample(kernel);
  }
  mutex_unlock(&kernel->lock);
  if (!rc) {
    wake_up_all(&kernel->events);
  }
  return IRQ_HANDLED;
}

static void ag_release_vectors(void *data) {
  pci_free_irq_vectors(data);
}

int ag_setup_interrupts(struct pci_dev *pci, struct ag_kernel *kernel,
                        const struct ag_pci_inventory *inventory) {
  unsigned int limit = min_t(unsigned int, inventory->link.vectors, AG_MAX_VECTORS);
  u64 capabilities = 0;
  int count, vector, rc;

  count = pci_alloc_irq_vectors(pci, 1, limit, PCI_IRQ_MSIX);
  if (count < 0) {
    return count;
  }
  /* Each managed request is torn down before the underlying vectors. */
  rc = devm_add_action_or_reset(&pci->dev, ag_release_vectors, pci);
  if (rc) {
    return rc;
  }
  if (PAGE_SIZE == DRM_AIGPU_PAGE_BYTES) {
    capabilities = DRM_AIGPU_CAP_MEMORY | DRM_AIGPU_CAP_GEM_SHMEM | DRM_AIGPU_CAP_MANAGED
                 | DRM_AIGPU_CAP_SOFTWARE_QUEUES;
  }
  rc = ag_start(&kernel->core, inventory, capabilities, count);
  if (rc) {
    return rc;
  }
  rc = ag_kernel_detect_health(kernel);
  if (rc) {
    return rc;
  }
  for (vector = 0; vector < count; ++vector) {
    struct ag_irq *handler = &kernel->interrupts[vector];
    int irq = pci_irq_vector(pci, vector);

    if (irq < 0) {
      return irq;
    }
    handler->kernel = kernel;
    handler->vector = vector;
    rc = devm_request_threaded_irq(&pci->dev, irq, NULL, ag_threaded_interrupt,
                                   IRQF_ONESHOT, "aigpu_drm", handler);
    if (rc) {
      return rc;
    }
  }
  return 0;
}

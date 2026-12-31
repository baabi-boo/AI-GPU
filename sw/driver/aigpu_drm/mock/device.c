// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include "../attest/internal.h"
#include <uapi/drm/aigpu_queue.h>

#include <stdlib.h>
#include <time.h>

static int ag_init_waiters(struct ag_mock_device *device) {
  pthread_condattr_t attr;
  int rc = pthread_condattr_init(&attr);

  if (rc) {
    return -rc;
  }
  rc = pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
  if (!rc) {
    rc = pthread_cond_init(&device->changed, &attr);
  }
  pthread_condattr_destroy(&attr);
  return -rc;
}

int ag_mock_probe(const struct ag_pci_image *image, unsigned int vector_budget,
                  struct ag_mock_device **out) {
  struct ag_pci_inventory inventory;
  struct ag_mock_device *device;
  unsigned int vectors;
  int rc;

  if (!image || !out || !vector_budget) {
    return -EINVAL;
  }
  rc = ag_pci_decode(image, &inventory);
  if (rc) {
    return rc;
  }
  vectors = vector_budget < AG_MAX_VECTORS ? vector_budget : AG_MAX_VECTORS;
  if (vectors > inventory.link.vectors) {
    vectors = inventory.link.vectors;
  }

  device = calloc(1, sizeof(*device));
  if (!device) {
    return -ENOMEM;
  }
  device->image = *image;
  rc = ag_start(&device->core, &inventory, DRM_AIGPU_CAP_MOCK | DRM_AIGPU_CAP_MEMORY
                | DRM_AIGPU_CAP_LOCAL_MODEL | DRM_AIGPU_CAP_MANAGED
                | DRM_AIGPU_CAP_SOFTWARE_QUEUES, vectors);
  if (!rc) {
    rc = -pthread_mutex_init(&device->lock, NULL);
  }
  if (!rc) {
    rc = ag_init_waiters(device);
    if (rc) {
      pthread_mutex_destroy(&device->lock);
    }
  }
  if (rc) {
    free(device);
    return rc;
  }
  *out = device;
  return 0;
}

int ag_mock_open(struct ag_mock_device *device, __u32 uid, int admin, struct ag_mock_file **out) {
  struct ag_mock_file *file;
  int rc;

  if (!device || !out || (admin != 0 && admin != 1)) {
    return -EINVAL;
  }
  file = calloc(1, sizeof(*file));
  if (!file) {
    return -ENOMEM;
  }
  file->device = device;
  pthread_mutex_lock(&device->lock);
  rc = ag_attach(&device->core, &file->core, uid, admin != 0);
  pthread_mutex_unlock(&device->lock);
  if (rc) {
    free(file);
    return rc;
  }
  *out = file;
  return 0;
}

int ag_mock_interrupt(struct ag_mock_device *device, __u32 vector) {
  int rc;

  if (!device) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  if (!device->core.removed && vector < device->core.inventory.link.active_vectors
      && (device->masked & (1ULL << vector))) {
    device->pending |= 1ULL << vector;
    pthread_mutex_unlock(&device->lock);
    return 0;
  }
  rc = ag_interrupt(&device->core, vector);
  if (!rc) {
    pthread_cond_broadcast(&device->changed);
  }
  pthread_mutex_unlock(&device->lock);
  return rc;
}

int ag_mock_audit(struct ag_mock_device *device) {
  int rc;

  if (!device) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  rc = ag_check(&device->core);
  pthread_mutex_unlock(&device->lock);
  return rc;
}

int ag_mock_unplug(struct ag_mock_device *device) {
  if (!device) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  ag_unplug(&device->core);
  pthread_cond_broadcast(&device->changed);
  pthread_mutex_unlock(&device->lock);
  return 0;
}

int ag_mock_close(struct ag_mock_file *file) {
  struct ag_mock_device *device;

  if (!file) {
    return -EINVAL;
  }
  device = file->device;
  pthread_mutex_lock(&device->lock);
  if (file->executors) {
    pthread_mutex_unlock(&device->lock);
    return -EBUSY;
  }
  ag_detach(&file->core);
  pthread_cond_broadcast(&device->changed);
  pthread_mutex_unlock(&device->lock);
  free(file);
  return 0;
}

int ag_mock_destroy(struct ag_mock_device *device) {
  if (!device) {
    return -EINVAL;
  }
  if (device->core.files) {
    return -EBUSY;
  }
  if (device->core.attester) {
    device->core.attester->destroy(device->core.attester);
    device->core.attester = NULL;
  }
  pthread_cond_destroy(&device->changed);
  pthread_mutex_destroy(&device->lock);
  free(device);
  return 0;
}

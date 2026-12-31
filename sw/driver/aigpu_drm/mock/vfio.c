// SPDX-License-Identifier: Apache-2.0
#include "internal.h"

#include <aigpu/vfio.h>
#include <stdint.h>

/* Private file-offset layout for synthetic regions. Only populated BARs
 * have a region. 48 bits fit the mock's maximum aperture size. */
#define AG_VFIO_REGION_STRIDE (1ULL << 48)

static int ag_vfio_info(struct vfio_device_info *info) {
  if (info->argsz != sizeof(*info)) {
    return -EINVAL;
  }
  memset(info, 0, sizeof(*info));
  info->argsz = sizeof(*info);
  info->flags = VFIO_DEVICE_FLAGS_PCI;
  info->num_regions = VFIO_PCI_NUM_REGIONS;
  info->num_irqs = VFIO_PCI_NUM_IRQS;
  return 0;
}

static int ag_vfio_region(struct ag_mock_device *device, struct vfio_region_info *region) {
  __u32 index = region->index;

  if (region->argsz != sizeof(*region) || index >= VFIO_PCI_NUM_REGIONS) {
    return -EINVAL;
  }
  memset(region, 0, sizeof(*region));
  region->argsz = sizeof(*region);
  region->index = index;
  region->offset = index * AG_VFIO_REGION_STRIDE;
  if (index < AG_PCI_BARS) {
    region->size = device->image.bar_bytes[index];
  } else if (index == VFIO_PCI_CONFIG_REGION_INDEX) {
    region->size = AG_PCI_CONFIG_BYTES;
  }
  if (region->size) {
    region->flags = VFIO_REGION_INFO_FLAG_READ;
  }
  return 0;
}

static int ag_vfio_irq(struct ag_mock_device *device, struct vfio_irq_info *irq) {
  __u32 index = irq->index;

  if (irq->argsz != sizeof(*irq) || index >= VFIO_PCI_NUM_IRQS) {
    return -EINVAL;
  }
  irq->flags = 0;
  irq->count = 0;
  if (index == VFIO_PCI_MSIX_IRQ_INDEX) {
    irq->count = device->core.inventory.link.active_vectors;
  }
  return 0;
}

static int ag_mock_query_locked(struct ag_mock_device *device, unsigned int command,
                                void *payload, size_t bytes) {
  if (device->core.removed) {
    return -ENODEV;
  }
  switch (command) {
  case VFIO_DEVICE_GET_INFO: {
    struct vfio_device_info info;
    int rc;

    if (bytes != sizeof(info)) {
      return -EINVAL;
    }
    memcpy(&info, payload, bytes);
    rc = ag_vfio_info(&info);
    if (!rc) {
      memcpy(payload, &info, bytes);
    }
    return rc;
  }
  case VFIO_DEVICE_GET_REGION_INFO: {
    struct vfio_region_info region;
    int rc;

    if (bytes != sizeof(region)) {
      return -EINVAL;
    }
    memcpy(&region, payload, bytes);
    rc = ag_vfio_region(device, &region);
    if (!rc) {
      memcpy(payload, &region, bytes);
    }
    return rc;
  }
  case VFIO_DEVICE_GET_IRQ_INFO: {
    struct vfio_irq_info irq;
    int rc;

    if (bytes != sizeof(irq)) {
      return -EINVAL;
    }
    memcpy(&irq, payload, bytes);
    rc = ag_vfio_irq(device, &irq);
    if (!rc) {
      memcpy(payload, &irq, bytes);
    }
    return rc;
  }
  default:
    return -ENOTTY;
  }
}

static int ag_mock_vfio_query(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct ag_mock_device *device = opaque;
  int rc;

  if (!device || !payload) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  rc = ag_mock_query_locked(device, command, payload, bytes);
  pthread_mutex_unlock(&device->lock);
  return rc;
}

static void ag_read_bar(struct ag_mock_device *device, __u32 bar, __u64 offset,
                        __u8 *data, size_t bytes) {
  const struct ag_bar_region *pending = &device->core.inventory.pending;
  const struct ag_bar_region *table = &device->core.inventory.table;
  __u64 position;

  memset(data, 0, bytes);
  if (!bar && offset < AG_IDENTITY_BYTES) {
    size_t available = AG_IDENTITY_BYTES - offset;

    memcpy(data, device->image.identity + offset, bytes < available ? bytes : available);
  }
  if (bar == pending->bar) {
    for (position = 0; position < sizeof(device->pending); ++position) {
      __u64 location = pending->offset + position;

      if (offset <= location && location < offset + bytes) {
        data[location - offset] = device->pending >> (position * 8);
      }
    }
  }
  if (bar == table->bar) {
    for (position = 0; position < device->core.inventory.link.vectors; ++position) {
      __u64 location = table->offset + position * 16 + 12;

      if (offset <= location && location < offset + bytes) {
        data[location - offset] = position >= device->core.inventory.link.active_vectors
                                || (device->masked & (1ULL << position));
      }
    }
  }
}

static int ag_mock_vfio_read(void *opaque, __u64 offset, void *payload, size_t bytes) {
  struct ag_mock_device *device = opaque;
  __u64 region = offset / AG_VFIO_REGION_STRIDE;
  __u64 at = offset % AG_VFIO_REGION_STRIDE;
  int rc = 0;

  if (!device || !payload || !bytes || bytes > AG_CONTROL_BYTES) {
    return -EINVAL;
  }
  pthread_mutex_lock(&device->lock);
  if (device->core.removed) {
    rc = -ENODEV;
  } else if (region == VFIO_PCI_CONFIG_REGION_INDEX && at + bytes <= AG_PCI_CONFIG_BYTES) {
    memcpy(payload, device->image.config + at, bytes);
  } else if (region < AG_PCI_BARS && at + bytes <= device->image.bar_bytes[region]) {
    ag_read_bar(device, region, at, payload, bytes);
  } else {
    rc = -ERANGE;
  }
  pthread_mutex_unlock(&device->lock);
  return rc;
}

int ag_mock_vfio_reader(struct ag_mock_device *device, struct ag_vfio_reader *out) {
  __u32 i;

  if (!device || !out) {
    return -EINVAL;
  }
  for (i = 0; i < AG_PCI_BARS; ++i) {
    if (device->image.bar_bytes[i] > AG_VFIO_REGION_STRIDE) {
      return -EOVERFLOW;
    }
  }
  out->opaque = device;
  out->query = ag_mock_vfio_query;
  out->read = ag_mock_vfio_read;
  return 0;
}

int ag_mock_mask_vector(struct ag_mock_device *device, __u32 vector, int masked) {
  __u64 bit;
  int rc = 0;

  if (!device || (masked != 0 && masked != 1)
      || vector >= device->core.inventory.link.active_vectors) {
    return -EINVAL;
  }
  bit = 1ULL << vector;
  pthread_mutex_lock(&device->lock);
  if (device->core.removed) {
    rc = -ENODEV;
  } else if (masked) {
    device->masked |= bit;
  } else {
    device->masked &= ~bit;
    if (device->pending & bit) {
      device->pending &= ~bit;
      rc = ag_interrupt(&device->core, vector);
      if (!rc) {
        pthread_cond_broadcast(&device->changed);
      }
    }
  }
  pthread_mutex_unlock(&device->lock);
  return rc;
}

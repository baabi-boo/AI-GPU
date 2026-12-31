// SPDX-License-Identifier: Apache-2.0
#include <aigpu/vfio.h>

#include <errno.h>
#include <stdint.h>
#include <string.h>

static int ag_check_device(const struct ag_vfio_reader *reader) {
  struct vfio_device_info info = { .argsz = sizeof(info) };
  int rc = reader->query(reader->opaque, VFIO_DEVICE_GET_INFO, &info, sizeof(info));

  if (rc) {
    return rc;
  }
  if (info.argsz < offsetof(struct vfio_device_info, num_irqs) + sizeof(info.num_irqs)
      || !(info.flags & VFIO_DEVICE_FLAGS_PCI)
      || info.num_regions <= VFIO_PCI_CONFIG_REGION_INDEX || info.num_irqs <= VFIO_PCI_MSIX_IRQ_INDEX) {
    return -ENODEV;
  }
  return 0;
}

static int ag_get_region(const struct ag_vfio_reader *reader, __u32 index,
                         struct vfio_region_info *region) {
  int rc;

  memset(region, 0, sizeof(*region));
  region->argsz = sizeof(*region);
  region->index = index;
  rc = reader->query(reader->opaque, VFIO_DEVICE_GET_REGION_INFO, region, sizeof(*region));
  if (rc) {
    return rc;
  }
  if (region->index != index || region->argsz < sizeof(*region)
      || region->offset > INT64_MAX || region->size > INT64_MAX - region->offset) {
    return -EPROTO;
  }
  return 0;
}

static int ag_read_regions(const struct ag_vfio_reader *reader, struct ag_vfio_snapshot *snapshot) {
  struct vfio_region_info regions[AG_PCI_BARS + 1];
  const struct vfio_region_info *config = &regions[AG_PCI_BARS];
  const struct vfio_region_info *control = &regions[0];
  __u32 i, j;
  int rc;

  for (i = 0; i <= AG_PCI_BARS; ++i) {
    __u32 index = i == AG_PCI_BARS ? VFIO_PCI_CONFIG_REGION_INDEX : VFIO_PCI_BAR0_REGION_INDEX + i;
    const struct vfio_region_info *region = &regions[i];

    rc = ag_get_region(reader, index, &regions[i]);
    if (rc) {
      return rc;
    }
    if (!region->size) {
      continue;
    }
    for (j = 0; j < i; ++j) {
      const struct vfio_region_info *other = &regions[j];

      if (other->size && region->offset < other->offset + other->size
          && other->offset < region->offset + region->size) {
        return -EPROTO;
      }
    }
    if (i < AG_PCI_BARS) {
      snapshot->image.bar_bytes[i] = region->size;
    }
  }

  if (config->size < AG_PCI_CONFIG_BYTES || !(config->flags & VFIO_REGION_INFO_FLAG_READ)
      || control->size < AG_CONTROL_BYTES || !(control->flags & VFIO_REGION_INFO_FLAG_READ)) {
    return -ENODEV;
  }
  snapshot->config_offset = config->offset;
  snapshot->bar0_offset = control->offset;
  rc = reader->read(reader->opaque, config->offset, snapshot->image.config, AG_PCI_CONFIG_BYTES);
  if (rc) {
    return rc;
  }
  return reader->read(reader->opaque, control->offset, snapshot->image.identity, AG_IDENTITY_BYTES);
}

int ag_vfio_capture(const struct ag_vfio_reader *reader, struct ag_vfio_snapshot *out) {
  struct ag_vfio_snapshot snapshot = {0};
  struct vfio_irq_info irq = {
    .argsz = sizeof(irq),
    .index = VFIO_PCI_MSIX_IRQ_INDEX,
  };
  int rc;

  if (!reader || !reader->query || !reader->read || !out) {
    return -EINVAL;
  }
  rc = ag_check_device(reader);
  if (!rc) {
    rc = ag_read_regions(reader, &snapshot);
  }
  if (!rc) {
    rc = ag_pci_decode(&snapshot.image, &snapshot.inventory);
  }
  if (!rc) {
    rc = reader->query(reader->opaque, VFIO_DEVICE_GET_IRQ_INFO, &irq, sizeof(irq));
  }
  if (rc) {
    return rc;
  }
  if (irq.argsz < sizeof(irq) || irq.index != VFIO_PCI_MSIX_IRQ_INDEX
      || !irq.count || irq.count > snapshot.inventory.link.vectors) {
    return -EPROTO;
  }
  snapshot.interrupt_limit = irq.count;
  *out = snapshot;
  return 0;
}

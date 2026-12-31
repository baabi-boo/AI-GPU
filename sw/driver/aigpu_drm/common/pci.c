// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

#include <linux/pci_regs.h>

struct ag_capabilities {
  __u8 express;
  __u8 msix;
};

static __u16 ag_le16(const __u8 *data) {
  return (__u16)data[0] | ((__u16)data[1] << 8);
}

static __u32 ag_le32(const __u8 *data) {
  return (__u32)ag_le16(data) | ((__u32)ag_le16(data + 2) << 16);
}

static __u64 ag_le64(const __u8 *data) {
  return (__u64)ag_le32(data) | ((__u64)ag_le32(data + 4) << 32);
}

/* Each bit is one aligned configuration dword. Check whole sections that
 * we consume, including overlaps with unknown capability headers. */
static int ag_find_caps(const __u8 *config, struct ag_capabilities *caps) {
  __u64 occupied = 0;
  __u32 offset;

  if (!(ag_le16(config + PCI_STATUS) & PCI_STATUS_CAP_LIST)) {
    return -ENODEV;
  }
  offset = config[PCI_CAPABILITY_LIST];
  while (offset) {
    __u32 bytes = 4;
    __u64 mask;

    if (offset < 0x40 || offset % 4) {
      return -EINVAL;
    }
    switch (config[offset]) {
    case PCI_CAP_ID_EXP:
      if (caps->express) {
        return -EINVAL;
      }
      caps->express = offset;
      switch (config[offset + PCI_EXP_FLAGS] & PCI_EXP_FLAGS_VERS) {
      case 1:
        bytes = PCI_CAP_EXP_ENDPOINT_SIZEOF_V1;
        break;
      case 2:
        bytes = PCI_CAP_EXP_ENDPOINT_SIZEOF_V2;
        break;
      default:
        return -EOPNOTSUPP;
      }
      break;
    case PCI_CAP_ID_MSIX:
      if (caps->msix) {
        return -EINVAL;
      }
      caps->msix = offset;
      bytes = PCI_MSIX_PBA + 4;
      break;
    default:
      break;
    }
    if (offset + bytes > AG_PCI_CONFIG_BYTES) {
      return -EINVAL;
    }
    mask = ((1ULL << (bytes / 4)) - 1) << (offset / 4);
    if (occupied & mask) {
      return -EINVAL;
    }
    occupied |= mask;
    offset = config[offset + PCI_CAP_LIST_NEXT];
  }
  return caps->express && caps->msix ? 0 : -ENODEV;
}

static bool ag_link_width(__u8 width) {
  return width == 1 || width == 2 || width == 4 || width == 8 || width == 12
      || width == 16 || width == 32;
}

static int ag_decode_link(const __u8 *config, const struct ag_capabilities *caps,
                          struct drm_aigpu_link *link) {
  const __u8 *express = config + caps->express;
  __u16 flags = ag_le16(express + PCI_EXP_FLAGS);
  __u32 limits = ag_le32(express + PCI_EXP_LNKCAP);
  __u16 status = ag_le16(express + PCI_EXP_LNKSTA);

  if ((flags & PCI_EXP_FLAGS_TYPE) || !(flags & PCI_EXP_FLAGS_VERS)) {
    return -ENODEV;
  }
  link->vendor = ag_le16(config + PCI_VENDOR_ID);
  link->device = ag_le16(config + PCI_DEVICE_ID);
  link->revision = config[PCI_REVISION_ID];
  link->max_generation = limits & PCI_EXP_LNKCAP_SLS;
  link->max_width = (limits & PCI_EXP_LNKCAP_MLW) >> 4;
  link->generation = status & PCI_EXP_LNKSTA_CLS;
  link->width = (status & PCI_EXP_LNKSTA_NLW) >> 4;
  if (!link->max_generation || link->max_generation > 6 || !ag_link_width(link->max_width)) {
    return -EOPNOTSUPP;
  }
  if ((status & PCI_EXP_LNKSTA_LT) || !link->generation || !link->width) {
    return -EAGAIN;
  }
  if (!ag_link_width(link->width) || link->width > link->max_width
      || link->generation > link->max_generation) {
    return -EINVAL;
  }
  return 0;
}

static int ag_validate_bars(const struct ag_pci_image *image) {
  __u64 starts[AG_PCI_BARS] = {0};
  __u32 i, j;

  if (image->bar_bytes[0] < AG_CONTROL_BYTES) {
    return -ENODEV;
  }
  for (i = 0; i < AG_PCI_BARS; ++i) {
    const __u8 *base = image->config + PCI_BASE_ADDRESS_0 + 4 * i;
    __u32 low = ag_le32(base);
    __u32 type = low & PCI_BASE_ADDRESS_MEM_TYPE_MASK;
    __u64 size = image->bar_bytes[i];
    __u64 start = low & PCI_BASE_ADDRESS_MEM_MASK;

    if (!size && !low) {
      continue;
    }
    if (low & PCI_BASE_ADDRESS_SPACE_IO) {
      return -EOPNOTSUPP;
    }
    if (i == 0 && (low & PCI_BASE_ADDRESS_MEM_PREFETCH)) {
      return -EINVAL;
    }
    if (type == PCI_BASE_ADDRESS_MEM_TYPE_64) {
      if (i + 1 == AG_PCI_BARS || image->bar_bytes[i + 1]) {
        return -EINVAL;
      }
      start |= (__u64)ag_le32(base + 4) << 32;
    } else if (type != PCI_BASE_ADDRESS_MEM_TYPE_32 || size > (1ULL << 32) - start) {
      return -EINVAL;
    }
    if (size < 16 || (size & (size - 1)) || !start || (start & (size - 1))
        || start > AG_MAX_U64 - (size - 1)) {
      return -EINVAL;
    }
    for (j = 0; j < i; ++j) {
      if (starts[j] && start <= starts[j] + (image->bar_bytes[j] - 1)
          && starts[j] <= start + (size - 1)) {
        return -EINVAL;
      }
    }
    starts[i] = start;
    if (type == PCI_BASE_ADDRESS_MEM_TYPE_64) {
      ++i;
    }
  }
  return 0;
}

static int ag_region(const struct ag_pci_image *image, __u32 location, __u64 size,
                     struct ag_bar_region *region) {
  __u32 index = location & PCI_MSIX_TABLE_BIR;
  __u32 offset = location & PCI_MSIX_TABLE_OFFSET;

  if (index >= AG_PCI_BARS || offset + size > image->bar_bytes[index]) {
    return -EINVAL;
  }
  if (!index && offset < AG_CONTROL_BYTES) {
    return -EINVAL;
  }
  region->bar = index;
  region->offset = offset;
  region->size = size;
  return 0;
}

static int ag_decode_msix(const struct ag_pci_image *image, const __u8 *caps,
                          struct ag_pci_inventory *out) {
  __u16 vectors = (ag_le16(caps + PCI_MSIX_FLAGS) & PCI_MSIX_FLAGS_QSIZE) + 1;
  const struct ag_bar_region *table = &out->table;
  const struct ag_bar_region *pending = &out->pending;
  int rc;

  rc = ag_region(image, ag_le32(caps + PCI_MSIX_TABLE), 16 * vectors, &out->table);
  if (rc) {
    return rc;
  }
  rc = ag_region(image, ag_le32(caps + PCI_MSIX_PBA), 8 * ((vectors + 63) / 64), &out->pending);
  if (rc) {
    return rc;
  }
  if (table->bar == pending->bar && table->offset < pending->offset + pending->size
      && pending->offset < table->offset + table->size) {
    return -EINVAL;
  }
  out->link.vectors = vectors;
  return 0;
}

static int ag_decode_identity(const __u8 *page, struct drm_aigpu_resources *resources) {
  if (ag_le32(page + AG_REG_MAGIC) != AG_PCI_MAGIC) {
    return -ENODEV;
  }
  if (ag_le32(page + AG_REG_VERSION) != AG_PCI_VERSION
      || ag_le32(page + AG_REG_PAGE_SIZE) != DRM_AIGPU_PAGE_BYTES) {
    return -EOPNOTSUPP;
  }
  if (ag_le32(page + AG_REG_RESERVED)) {
    return -EINVAL;
  }
  resources->clusters = ag_le64(page + AG_REG_CLUSTERS);
  resources->cache_banks = ag_le64(page + AG_REG_CACHE_BANKS);
  resources->channels = ag_le64(page + AG_REG_CHANNELS);
  resources->queues = ag_le64(page + AG_REG_QUEUES);
  resources->local_bytes = ag_le64(page + AG_REG_LOCAL);
  resources->system_bytes = ag_le64(page + AG_REG_SYSTEM);
  if (!resources->clusters || !resources->cache_banks || !resources->channels
      || !resources->queues || !resources->local_bytes || !resources->system_bytes
      || !ag_page_aligned(resources->local_bytes) || !ag_page_aligned(resources->system_bytes)
      || resources->system_bytes > (1ULL << 47) || resources->local_bytes > (1ULL << 47)) {
    return -EINVAL;
  }
  if (ag_channel_bytes(resources) == 0) {
    return -EINVAL;
  }
  return 0;
}

int ag_pci_decode(const struct ag_pci_image *image, struct ag_pci_inventory *out) {
  struct ag_pci_inventory inventory = {0};
  struct ag_capabilities caps = {0};
  const __u8 *config;
  int rc;

  if (!image || !out) {
    return -EINVAL;
  }
  config = image->config;
  if (!ag_le16(config + PCI_VENDOR_ID) || ag_le16(config + PCI_VENDOR_ID) == 0xffff
      || (config[PCI_HEADER_TYPE] & PCI_HEADER_TYPE_MASK) != PCI_HEADER_TYPE_NORMAL
      || (ag_le32(config + PCI_CLASS_REVISION) >> 8) != AG_PCI_CLASS) {
    return -ENODEV;
  }
  rc = ag_find_caps(config, &caps);
  if (!rc) {
    rc = ag_decode_link(config, &caps, &inventory.link);
  }
  if (!rc) {
    rc = ag_validate_bars(image);
  }
  if (!rc) {
    rc = ag_decode_msix(image, config + caps.msix, &inventory);
  }
  if (!rc) {
    rc = ag_decode_identity(image->identity, &inventory.available);
  }
  if (!rc) {
    *out = inventory;
  }
  return rc;
}

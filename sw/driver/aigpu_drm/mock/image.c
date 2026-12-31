// SPDX-License-Identifier: Apache-2.0
#include <aigpu/mock.h>

#include <errno.h>
#include <linux/pci_regs.h>
#include <string.h>

static void ag_store16(__u8 *bytes, __u16 value) {
  bytes[0] = value;
  bytes[1] = value >> 8;
}

static void ag_store32(__u8 *bytes, __u32 value) {
  ag_store16(bytes, value);
  ag_store16(bytes + 2, value >> 16);
}

static void ag_store64(__u8 *bytes, __u64 value) {
  ag_store32(bytes, value);
  ag_store32(bytes + 4, value >> 32);
}

int ag_mock_image(const struct drm_aigpu_resources *resources, struct ag_pci_image *image) {
  struct ag_pci_image result = {0};
  struct ag_pci_inventory check;
  __u8 *config = result.config;
  __u8 *page = result.identity;
  __u8 *express = config + 0x40;
  __u8 *msix = config + 0x90;
  int rc;

  if (!resources || !image) {
    return -EINVAL;
  }
  /* Synthetic identifiers only. They are absent from the driver ID table. */
  ag_store16(config + PCI_VENDOR_ID, 0xfffe);
  ag_store16(config + PCI_DEVICE_ID, 0xe200);
  ag_store16(config + PCI_STATUS, PCI_STATUS_CAP_LIST);
  ag_store32(config + PCI_CLASS_REVISION, (AG_PCI_CLASS << 8) | 1);
  ag_store64(config + PCI_BASE_ADDRESS_0, 0x100000000ULL | PCI_BASE_ADDRESS_MEM_TYPE_64);
  result.bar_bytes[0] = 1U << 16;
  config[PCI_CAPABILITY_LIST] = 0x40;
  express[PCI_CAP_LIST_ID] = PCI_CAP_ID_EXP;
  express[PCI_CAP_LIST_NEXT] = 0x90;
  ag_store16(express + PCI_EXP_FLAGS, 2);
  ag_store32(express + PCI_EXP_LNKCAP, (16 << 4) | 6);
  ag_store16(express + PCI_EXP_LNKSTA, (16 << 4) | 6);
  msix[PCI_CAP_LIST_ID] = PCI_CAP_ID_MSIX;
  ag_store16(msix + PCI_MSIX_FLAGS, AG_MAX_VECTORS - 1);
  ag_store32(msix + PCI_MSIX_TABLE, 0x4000);
  ag_store32(msix + PCI_MSIX_PBA, 0x8000);
  ag_store32(page + AG_REG_MAGIC, AG_PCI_MAGIC);
  ag_store32(page + AG_REG_VERSION, AG_PCI_VERSION);
  ag_store32(page + AG_REG_PAGE_SIZE, DRM_AIGPU_PAGE_BYTES);
  ag_store64(page + AG_REG_CLUSTERS, resources->clusters);
  ag_store64(page + AG_REG_CACHE_BANKS, resources->cache_banks);
  ag_store64(page + AG_REG_CHANNELS, resources->channels);
  ag_store64(page + AG_REG_QUEUES, resources->queues);
  ag_store64(page + AG_REG_LOCAL, resources->local_bytes);
  ag_store64(page + AG_REG_SYSTEM, resources->system_bytes);

  rc = ag_pci_decode(&result, &check);
  if (!rc) {
    *image = result;
  }
  return rc;
}

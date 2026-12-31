/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_PCI_H
#define AIGPU_PCI_H

#include <uapi/drm/aigpu_drm.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AG_PCI_CONFIG_BYTES 256U
#define AG_PCI_BARS 6U
#define AG_PCI_CLASS 0x120000U
#define AG_MAX_VECTORS 16U
#define AG_CONTROL_BYTES 4096U
#define AG_IDENTITY_BYTES 64U

/* Proposed little-endian BAR0 register contract. */
#define AG_REG_MAGIC 0x00U
#define AG_REG_VERSION 0x04U
#define AG_REG_PAGE_SIZE 0x08U
#define AG_REG_RESERVED 0x0cU
#define AG_REG_CLUSTERS 0x10U
#define AG_REG_CACHE_BANKS 0x18U
#define AG_REG_CHANNELS 0x20U
#define AG_REG_QUEUES 0x28U
#define AG_REG_LOCAL 0x30U
#define AG_REG_SYSTEM 0x38U
#define AG_PCI_MAGIC 0x32424741U /* AGB2 */
#define AG_PCI_VERSION 1U

struct ag_pci_image {
  __u8 config[AG_PCI_CONFIG_BYTES];
  __u8 identity[AG_IDENTITY_BYTES];
  __u64 bar_bytes[AG_PCI_BARS];
};

struct ag_bar_region {
  __u32 bar;
  __u32 offset;
  __u64 size;
};

struct ag_pci_inventory {
  struct drm_aigpu_link link;
  struct drm_aigpu_resources available;
  struct ag_bar_region table;
  struct ag_bar_region pending;
};

/* Snapshots omit physical addresses from the exported inventory. */
int ag_pci_decode(const struct ag_pci_image *image, struct ag_pci_inventory *out);

#ifdef __cplusplus
}
#endif
#endif

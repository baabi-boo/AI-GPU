// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

#include <linux/pci_regs.h>

static struct ag_pci_image make_image(void) {
  struct drm_aigpu_resources limits = resources();
  struct ag_pci_image image;

  CHECK(!ag_mock_image(&limits, &image));
  return image;
}

static void reject(struct ag_pci_image image, int expected) {
  struct ag_pci_inventory out;
  struct ag_pci_inventory unchanged;
  struct ag_mock_device *device = NULL;

  memset(&out, 0xac, sizeof(out));
  memcpy(&unchanged, &out, sizeof(out));
  CHECK(ag_pci_decode(&image, &out) == expected);
  CHECK(!memcmp(&out, &unchanged, sizeof(out)));
  CHECK(ag_mock_probe(&image, 1, &device) == expected && !device);
}

static void check_capabilities(void) {
  struct ag_pci_image image = make_image();
  struct ag_pci_inventory out;
  struct drm_aigpu_resources limits = resources();

  CHECK(!ag_pci_decode(&image, &out));
  CHECK(out.link.max_generation == 6 && out.link.generation == 6);
  CHECK(out.link.max_width == 16 && out.link.width == 16);
  CHECK(out.link.revision == 1 && out.link.vectors == 16);
  CHECK(out.link.active_vectors == 0);
  CHECK(!memcmp(&limits, &out.available, sizeof(limits)));
  CHECK(out.table.bar == 0 && out.table.offset == 0x4000 && out.table.size == 256);
  CHECK(out.pending.bar == 0 && out.pending.offset == 0x8000 && out.pending.size == 8);
  image.config[0x40 + PCI_EXP_LNKSTA] = 0x84;
  image.config[0x40 + PCI_EXP_LNKSTA + 1] = 0;
  CHECK(!ag_pci_decode(&image, &out));
  CHECK(out.link.width == 8 && out.link.generation == 4);
  image.config[0x40 + PCI_EXP_LNKSTA + 1] = 8;
  reject(image, -EAGAIN);
  image = make_image();
  image.config[0x40 + PCI_EXP_LNKCAP] = 7;
  reject(image, -EOPNOTSUPP);
  image = make_image();
  image.config[0x40 + PCI_EXP_LNKSTA] = 7;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x40 + PCI_EXP_FLAGS] = 0x42;
  reject(image, -ENODEV);
  image = make_image();
  image.config[PCI_STATUS] = 0;
  reject(image, -ENODEV);
  image = make_image();
  image.config[PCI_HEADER_TYPE] = PCI_HEADER_TYPE_BRIDGE;
  reject(image, -ENODEV);
  image = make_image();
  image.config[0x40 + PCI_CAP_LIST_NEXT] = 0x40;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x40 + PCI_CAP_LIST_NEXT] = 0x64;
  memcpy(image.config + 0x64, image.config + 0x90, 12);
  reject(image, -EINVAL);
  image.config[0x40 + PCI_EXP_FLAGS] = 1;
  CHECK(!ag_pci_decode(&image, &out));
  image.config[0x40 + PCI_EXP_FLAGS] = 3;
  reject(image, -EOPNOTSUPP);
  image = make_image();
  image.config[0x40 + PCI_CAP_LIST_NEXT] = 0x50;
  reject(image, -EINVAL);
  image = make_image();
  image.config[PCI_CAPABILITY_LIST] = 0xfc;
  image.config[0xfc] = PCI_CAP_ID_MSIX;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_CAP_LIST_NEXT] = 0xf0;
  image.config[0xf0] = PCI_CAP_ID_MSIX;
  reject(image, -EINVAL);
  image.config[0xf0] = 0x09;
  CHECK(!ag_pci_decode(&image, &out));
  image.config[0xf1] = 0xf1;
  reject(image, -EINVAL);
}

static void check_bars(void) {
  struct ag_pci_image image = make_image();
  struct ag_pci_inventory inventory;

  image.bar_bytes[0] = 0;
  reject(image, -ENODEV);
  image = make_image();
  image.bar_bytes[1] = 4096;
  reject(image, -EINVAL);
  image = make_image();
  image.config[PCI_BASE_ADDRESS_0] |= PCI_BASE_ADDRESS_MEM_PREFETCH;
  reject(image, -EINVAL);
  image = make_image();
  image.config[PCI_BASE_ADDRESS_0] |= PCI_BASE_ADDRESS_SPACE_IO;
  reject(image, -EOPNOTSUPP);
  image = make_image();
  image.config[PCI_BASE_ADDRESS_2] = 4;
  image.config[PCI_BASE_ADDRESS_3] = 1;
  image.bar_bytes[2] = 4096;
  reject(image, -EINVAL);
  image.config[PCI_BASE_ADDRESS_3] = 2;
  image.config[0x90 + PCI_MSIX_TABLE] = 2;
  image.config[0x90 + PCI_MSIX_TABLE + 1] = 0;
  CHECK(!ag_pci_decode(&image, &inventory));
  CHECK(inventory.table.bar == 2 && inventory.table.offset == 0);
  image.bar_bytes[2] = 128;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_MSIX_PBA + 1] = 0x40;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_MSIX_PBA + 1] = 0x0f;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_MSIX_TABLE] = 6;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_MSIX_TABLE] = 0xf8;
  image.config[0x90 + PCI_MSIX_TABLE + 1] = 0xff;
  reject(image, -EINVAL);
  image = make_image();
  image.config[0x90 + PCI_MSIX_FLAGS] = 0xff;
  image.config[0x90 + PCI_MSIX_FLAGS + 1] = 7;
  image.config[0x90 + PCI_MSIX_PBA + 1] = 0xc0;
  CHECK(!ag_pci_decode(&image, &inventory));
  CHECK(inventory.link.vectors == 2048 && inventory.pending.size == 256);
  image.identity[AG_REG_MAGIC] ^= 1;
  reject(image, -ENODEV);
  image = make_image();
  image.identity[AG_REG_VERSION] = 2;
  reject(image, -EOPNOTSUPP);
  image = make_image();
  image.identity[AG_REG_LOCAL + 1] = 16;
  reject(image, -EINVAL);
}

struct filtered {
  struct ag_vfio_reader reader;
  int fault;
};

static int changed_query(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct filtered *state = opaque;
  int rc = state->reader.query(state->reader.opaque, command, payload, bytes);

  if (!rc && command == VFIO_DEVICE_GET_INFO && state->fault == 1) {
    ((struct vfio_device_info *)payload)->num_regions = 0;
  }
  if (!rc && command == VFIO_DEVICE_GET_IRQ_INFO && state->fault == 2) {
    ((struct vfio_irq_info *)payload)->count = 17;
  }
  if (!rc && command == VFIO_DEVICE_GET_REGION_INFO) {
    struct vfio_region_info *region = payload;

    if (state->fault == 3 && region->index == VFIO_PCI_CONFIG_REGION_INDEX) {
      region->offset = 0;
    }
    if (state->fault == 4 && !region->index) {
      region->flags = 0;
    }
    if (state->fault == 5) {
      region->offset = UINT64_MAX;
    }
  }
  return rc;
}

static int changed_read(void *opaque, __u64 offset, void *payload, size_t bytes) {
  struct filtered *state = opaque;

  if (state->fault == 6) {
    return -EIO;
  }
  return state->reader.read(state->reader.opaque, offset, payload, bytes);
}

static void check_vfio(void) {
  struct ag_mock_device *device = probe();
  struct ag_vfio_snapshot result;
  struct ag_vfio_snapshot old;
  struct filtered reader = {0};
  struct ag_vfio_reader filter = { &reader, changed_query, changed_read };
  struct ag_pci_image expected = make_image();
  const int errors[] = { -ENODEV, -EPROTO, -EPROTO, -ENODEV, -EPROTO, -EIO };
  unsigned int i;
  __u8 scratch[16];

  CHECK(!ag_mock_vfio_reader(device, &reader.reader));
  CHECK(!ag_vfio_capture(&filter, &result));
  CHECK(result.interrupt_limit == 4 && result.config_offset != result.bar0_offset);
  CHECK(!memcmp(&expected, &result.image, sizeof(expected)));
  old = result;
  for (i = 0; i < sizeof(errors) / sizeof(*errors); ++i) {
    reader.fault = i + 1;
    CHECK(ag_vfio_capture(&filter, &result) == errors[i]);
    CHECK(!memcmp(&result, &old, sizeof(old)));
  }
  CHECK(reader.reader.read(device, result.config_offset + 250, scratch, sizeof(scratch)) == -ERANGE);
  CHECK(reader.reader.query(device, VFIO_DEVICE_RESET, scratch, sizeof(scratch)) == -ENOTTY);
  CHECK(reader.reader.query(device, VFIO_DEVICE_GET_INFO, scratch, sizeof(scratch)) == -EINVAL);
  CHECK(!ag_mock_unplug(device));
  CHECK(ag_vfio_capture(&reader.reader, &result) == -ENODEV);
  CHECK(reader.reader.read(device, 0, scratch, sizeof(scratch)) == -ENODEV);
  CHECK(!ag_mock_destroy(device));
}

static void check_bit_changes(void) {
  struct ag_pci_image original = make_image();
  unsigned int i, bit;

  for (i = 0; i < sizeof(original); ++i) {
    for (bit = 0; bit < 8; ++bit) {
      struct ag_pci_image image = original;
      struct ag_pci_inventory out;
      int rc;

      ((unsigned char *)&image)[i] ^= 1U << bit;
      rc = ag_pci_decode(&image, &out);
      CHECK(rc <= 0);
      if (rc) {
        continue;
      }
      CHECK(out.link.width <= out.link.max_width && out.link.generation <= 6);
      CHECK(out.table.bar < AG_PCI_BARS && out.pending.bar < AG_PCI_BARS);
      CHECK(out.table.offset + out.table.size <= image.bar_bytes[out.table.bar]);
      CHECK(out.pending.offset + out.pending.size <= image.bar_bytes[out.pending.bar]);
      CHECK(out.table.size == 16U * out.link.vectors);
      CHECK(out.pending.size == 8U * ((out.link.vectors + 63U) / 64U));
      CHECK(out.available.system_bytes % 4096 == 0);
      CHECK(out.available.local_bytes % 4096 == 0);
    }
  }
}

int main(void) {
  check_capabilities();
  check_bars();
  check_vfio();
  check_bit_changes();
  return pass("PCI capability chains, BARs, VFIO reads and bit changes");
}

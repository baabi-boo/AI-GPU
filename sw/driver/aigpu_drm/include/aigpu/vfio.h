/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_VFIO_H
#define AIGPU_DRM_VFIO_H

#include <aigpu/mock.h>
#include <linux/vfio.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Read-only VFIO discovery. The caller owns the endpoint and lifetime.
 * Both callbacks return zero after transferring exactly bytes, or -errno. */
struct ag_vfio_reader {
  void *opaque;
  int (*query)(void *opaque, unsigned int command, void *payload, size_t bytes);
  int (*read)(void *opaque, __u64 offset, void *payload, size_t bytes);
};

struct ag_vfio_snapshot {
  struct ag_pci_image image;
  struct ag_pci_inventory inventory;
  __u64 config_offset;
  __u64 bar0_offset;
  __u32 interrupt_limit;
};

int ag_vfio_capture(const struct ag_vfio_reader *reader, struct ag_vfio_snapshot *out);
int ag_mock_vfio_reader(struct ag_mock_device *device, struct ag_vfio_reader *out);

/* Simulated per-vector masks. Masked edges coalesce in the PBA. */
int ag_mock_mask_vector(struct ag_mock_device *device, __u32 vector, int masked);

#ifdef __cplusplus
}
#endif
#endif

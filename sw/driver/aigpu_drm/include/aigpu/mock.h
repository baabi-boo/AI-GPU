/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_MOCK_H
#define AIGPU_DRM_MOCK_H

#include <aigpu/pci.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

struct ag_mock_device;
struct ag_mock_file;

/* All functions return zero or a negative Linux errno. The mock has no
 * connection to a device node, host credential, or physical endpoint. */
int ag_mock_image(const struct drm_aigpu_resources *resources, struct ag_pci_image *image);
int ag_mock_probe(const struct ag_pci_image *image, unsigned int vector_budget,
                  struct ag_mock_device **out);
int ag_mock_open(struct ag_mock_device *device, __u32 uid, int admin, struct ag_mock_file **out);

/* Payload length must exactly match the ioctl. Unaligned buffers work. */
int ag_mock_ioctl(struct ag_mock_file *file, unsigned int command, void *payload, size_t bytes);
int ag_mock_poll(struct ag_mock_file *file, __u32 timeout_ms);
int ag_mock_interrupt(struct ag_mock_device *device, __u32 vector);
int ag_mock_audit(struct ag_mock_device *device);

/* Unplug wakes pollers. Keep files live until their operations have joined.
 * Destroy requires no outstanding files or competing device users. */
int ag_mock_unplug(struct ag_mock_device *device);
int ag_mock_close(struct ag_mock_file *file);
int ag_mock_destroy(struct ag_mock_device *device);

#ifdef __cplusplus
}
#endif
#endif

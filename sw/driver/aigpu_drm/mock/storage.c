// SPDX-License-Identifier: Apache-2.0
#include "../memory/memory.h"

int ag_storage_create(struct ag_device *device, __u32 domain, __u64 bytes,
                      struct ag_backing *backing) {
  if (!(device->capabilities & DRM_AIGPU_CAP_MOCK)
      || (domain != DRM_AIGPU_DOMAIN_SYSTEM && domain != DRM_AIGPU_DOMAIN_LOCAL)) {
    return -EOPNOTSUPP;
  }
  backing->data = ag_zeroed(bytes);
  if (!backing->data) {
    return -ENOMEM;
  }
  backing->owner = backing->data;
  return 0;
}

void ag_storage_release(struct ag_backing *backing) {
  ag_delete(backing->owner);
  memset(backing, 0, sizeof(*backing));
}

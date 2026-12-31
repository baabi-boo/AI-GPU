// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"
#include "../memory/memory.h"

#include <drm/drm_gem_shmem_helper.h>
#include <linux/dma-resv.h>
#include <linux/iosys-map.h>

/* Buffers stay private to the address space. Holding one kernel mapping
 * for the object's lifetime makes a validated scatter copy infallible
 * and keeps the close path independent of live device resources. */
int ag_storage_create(struct ag_device *device, __u32 domain, __u64 bytes,
                      struct ag_backing *backing) {
  struct ag_kernel *kernel = container_of(device, struct ag_kernel, core);
  struct drm_gem_shmem_object *shmem;
  struct iosys_map map = IOSYS_MAP_INIT_VADDR(NULL);
  int rc;

  if (domain != DRM_AIGPU_DOMAIN_SYSTEM || PAGE_SIZE != DRM_AIGPU_PAGE_BYTES) {
    return -EOPNOTSUPP;
  }
  shmem = drm_gem_shmem_create(&kernel->drm, bytes);
  if (IS_ERR(shmem)) {
    return PTR_ERR(shmem);
  }
  dma_resv_lock(shmem->base.resv, NULL);
  rc = drm_gem_shmem_vmap(shmem, &map);
  if (!rc && (map.is_iomem || iosys_map_is_null(&map))) {
    drm_gem_shmem_vunmap(shmem, &map);
    rc = -EOPNOTSUPP;
  }
  dma_resv_unlock(shmem->base.resv);
  if (rc) {
    drm_gem_object_put(&shmem->base);
    return rc;
  }
  backing->owner = shmem;
  backing->data = map.vaddr;
  return 0;
}

void ag_storage_release(struct ag_backing *backing) {
  struct drm_gem_shmem_object *shmem = backing->owner;
  struct iosys_map map = IOSYS_MAP_INIT_VADDR(backing->data);

  dma_resv_lock(shmem->base.resv, NULL);
  drm_gem_shmem_vunmap(shmem, &map);
  dma_resv_unlock(shmem->base.resv);
  drm_gem_object_put(&shmem->base);
  memset(backing, 0, sizeof(*backing));
}

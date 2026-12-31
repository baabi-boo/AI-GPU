// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../queue/internal.h"
#include "../health/internal.h"
#include "../attest/internal.h"
#include "../service/internal.h"
#include "../checkpoint/internal.h"

int ag_start(struct ag_device *device, const struct ag_pci_inventory *inventory,
             __u64 capabilities, __u16 vectors) {
  if (!vectors || vectors > AG_MAX_VECTORS || vectors > inventory->link.vectors) {
    return -EINVAL;
  }
  memset(device, 0, sizeof(*device));
  device->inventory = *inventory;
  device->inventory.link.active_vectors = vectors;
  device->capabilities = capabilities | DRM_AIGPU_CAP_EVENTS | DRM_AIGPU_CAP_SLICES;
  if (capabilities & DRM_AIGPU_CAP_MANAGED) {
    device->capabilities |= DRM_AIGPU_CAP_TIER | DRM_AIGPU_CAP_SERVICE | DRM_AIGPU_CAP_PAGE_IMAGE;
  }
  device->revision = 1;
  device->next_context = 1;
  device->next_object = 1;
  device->next_queue = 1;
  ag_default_layout(device);
  return 0;
}

int ag_attach(struct ag_device *device, struct ag_file *file, __u32 uid, bool admin) {
  if (device->removed) {
    return -ENODEV;
  }
  if (uid == DRM_AIGPU_PUBLIC) {
    return -EINVAL;
  }
  if (device->file_count == AG_MAX_FILES) {
    return -ENFILE;
  }
  memset(file, 0, sizeof(*file));
  file->uid = uid;
  file->admin = admin;
  file->device = device;
  file->next = device->files;
  device->files = file;
  device->opened = true;
  ++device->file_count;
  return 0;
}

void ag_detach(struct ag_file *file) {
  struct ag_device *device = file->device;
  struct ag_file **link = &device->files;
  __u32 i;

  while (*link != file) {
    link = &(*link)->next;
  }
  *link = file->next;
  --device->file_count;
  for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
    if (file->contexts[i].handle) {
      ag_drop_context(file, &file->contexts[i]);
    }
  }
  memset(file, 0, sizeof(*file));
}

void ag_unplug(struct ag_device *device) {
  __u32 index;

  if (device->removed) {
    return;
  }
  device->removed = true;
  for (index = 0; index < device->slice_count; ++index) {
    device->slices[index].state = DRM_AIGPU_SLICE_FAULTED;
    ag_invalidate_contexts(device, index);
  }
}

int ag_command_size(unsigned int command) {
  switch (command) {
  case DRM_IOCTL_AIGPU_QUERY:
  case DRM_IOCTL_AIGPU_LAYOUT:
  case DRM_IOCTL_AIGPU_SLICE:
  case DRM_IOCTL_AIGPU_CONTEXT:
  case DRM_IOCTL_AIGPU_EVENT:
  case DRM_IOCTL_AIGPU_MEMORY:
  case DRM_IOCTL_AIGPU_BO:
  case DRM_IOCTL_AIGPU_BIND:
  case DRM_IOCTL_AIGPU_TRANSLATE:
  case DRM_IOCTL_AIGPU_TRANSFER:
  case DRM_IOCTL_AIGPU_RESIDENCY:
  case DRM_IOCTL_AIGPU_FAULT:
  case DRM_IOCTL_AIGPU_QUEUE:
  case DRM_IOCTL_AIGPU_SUBMIT:
  case DRM_IOCTL_AIGPU_DOORBELL:
  case DRM_IOCTL_AIGPU_INSPECT:
  case DRM_IOCTL_AIGPU_STEP:
  case DRM_IOCTL_AIGPU_HEALTH:
  case DRM_IOCTL_AIGPU_HEALTH_LOG:
  case DRM_IOCTL_AIGPU_RECOVER:
  case DRM_IOCTL_AIGPU_ATTEST_INFO:
  case DRM_IOCTL_AIGPU_ATTEST:
  case DRM_IOCTL_AIGPU_CACHE:
  case DRM_IOCTL_AIGPU_TIER:
  case DRM_IOCTL_AIGPU_TRIM:
  case DRM_IOCTL_AIGPU_SERVICE:
  case DRM_IOCTL_AIGPU_PAGE_IMAGE:
    return _IOC_SIZE(command);
  default:
    return -ENOTTY;
  }
}

static int ag_query(struct ag_file *file, struct drm_aigpu_query *query) {
  struct ag_device *device = file->device;

  query->capabilities = device->capabilities;
  query->layout_revision = device->revision;
  query->link = device->inventory.link;
  query->available = device->inventory.available;
  query->slices = device->slice_count;
  query->page_bytes = DRM_AIGPU_PAGE_BYTES;
  query->max_contexts = DRM_AIGPU_MAX_CONTEXTS;
  query->event_depth = DRM_AIGPU_EVENT_DEPTH;
  return 0;
}

int ag_ioctl(struct ag_file *file, unsigned int command, void *payload, size_t bytes) {
  const struct drm_aigpu_header *header = payload;
  int size = ag_command_size(command);

  if (file->device->removed) {
    return -ENODEV;
  }
  if (size < 0) {
    return size;
  }
  if (bytes != (size_t)size || !payload || header->size != bytes) {
    return -EINVAL;
  }
  if (header->version != DRM_AIGPU_VERSION) {
    return -EPROTONOSUPPORT;
  }
  if (header->flags || header->reserved) {
    return -EINVAL;
  }
  switch (command) {
  case DRM_IOCTL_AIGPU_QUERY:
    return ag_query(file, payload);
  case DRM_IOCTL_AIGPU_LAYOUT:
    return ag_apply_layout(file, payload);
  case DRM_IOCTL_AIGPU_SLICE:
    return ag_slice_command(file, payload);
  case DRM_IOCTL_AIGPU_CONTEXT:
    return ag_context_command(file, payload);
  case DRM_IOCTL_AIGPU_EVENT:
    return ag_event_command(file, payload);
  case DRM_IOCTL_AIGPU_MEMORY:
    return ag_space_query(file, payload);
  case DRM_IOCTL_AIGPU_BO:
    return ag_object_command(file, payload);
  case DRM_IOCTL_AIGPU_BIND:
    return ag_bind_command(file, payload);
  case DRM_IOCTL_AIGPU_TRANSLATE:
    return ag_translate_command(file, payload);
  case DRM_IOCTL_AIGPU_TRANSFER:
    return ag_transfer_command(file, payload);
  case DRM_IOCTL_AIGPU_RESIDENCY:
    return ag_residency_command(file, payload);
  case DRM_IOCTL_AIGPU_FAULT:
    return ag_fault_command(file, payload);
  case DRM_IOCTL_AIGPU_QUEUE:
    return ag_queue_command(file, payload);
  case DRM_IOCTL_AIGPU_SUBMIT:
    return ag_submit_command(file, payload);
  case DRM_IOCTL_AIGPU_DOORBELL:
    return ag_doorbell_command(file, payload);
  case DRM_IOCTL_AIGPU_INSPECT:
    return ag_inspect_command(file, payload);
  case DRM_IOCTL_AIGPU_STEP:
    return ag_step_command(file, payload);
  case DRM_IOCTL_AIGPU_HEALTH:
    return ag_health_query(file, payload);
  case DRM_IOCTL_AIGPU_HEALTH_LOG:
    return ag_health_history(file, payload);
  case DRM_IOCTL_AIGPU_RECOVER:
    return ag_health_recover(file, payload);
  case DRM_IOCTL_AIGPU_ATTEST_INFO:
    return ag_attestation_info(file, payload);
  case DRM_IOCTL_AIGPU_ATTEST:
    return ag_attestation_quote(file, payload);
  case DRM_IOCTL_AIGPU_CACHE:
    return ag_cache_command(file, payload);
  case DRM_IOCTL_AIGPU_TIER:
    return ag_tier_command(file, payload);
  case DRM_IOCTL_AIGPU_TRIM:
    return ag_trim_command(file, payload);
  case DRM_IOCTL_AIGPU_SERVICE:
    return ag_service_command(file, payload);
  case DRM_IOCTL_AIGPU_PAGE_IMAGE:
    return ag_image_command(file, payload);
  default:
    return -ENOTTY;
  }
}

// Do not wake a dormant queue executor when a client polls completion
// or inspects a page. In particular a GET must not issue another WAIT.
bool ag_notifies(unsigned int command, const void *payload, int status) {
  if (status) {
    return command == DRM_IOCTL_AIGPU_TRANSFER && status == -EAGAIN;
  }
  switch (command) {
  case DRM_IOCTL_AIGPU_QUERY:
  case DRM_IOCTL_AIGPU_EVENT:
  case DRM_IOCTL_AIGPU_MEMORY:
  case DRM_IOCTL_AIGPU_TRANSLATE:
  case DRM_IOCTL_AIGPU_INSPECT:
  case DRM_IOCTL_AIGPU_HEALTH:
  case DRM_IOCTL_AIGPU_HEALTH_LOG:
  case DRM_IOCTL_AIGPU_ATTEST_INFO:
  case DRM_IOCTL_AIGPU_ATTEST:
  case DRM_IOCTL_AIGPU_CACHE:
  case DRM_IOCTL_AIGPU_TIER:
  case DRM_IOCTL_AIGPU_TRIM:
  case DRM_IOCTL_AIGPU_PAGE_IMAGE:
    return false;
  case DRM_IOCTL_AIGPU_SERVICE:
    return !(((const struct drm_aigpu_service *)payload)->policy.flags & DRM_AIGPU_SERVICE_DRY_RUN);
  case DRM_IOCTL_AIGPU_SLICE:
    return ((const struct drm_aigpu_slice *)payload)->operation != DRM_AIGPU_SLICE_GET;
  case DRM_IOCTL_AIGPU_CONTEXT:
    return ((const struct drm_aigpu_context *)payload)->operation != DRM_AIGPU_CONTEXT_GET;
  case DRM_IOCTL_AIGPU_BO:
    return ((const struct drm_aigpu_bo *)payload)->operation != DRM_AIGPU_BO_GET;
  case DRM_IOCTL_AIGPU_TRANSFER:
    return ((const struct drm_aigpu_transfer *)payload)->operation != DRM_AIGPU_TRANSFER_DOWNLOAD;
  case DRM_IOCTL_AIGPU_RESIDENCY: {
    __u32 op = ((const struct drm_aigpu_residency *)payload)->operation;

    return op != DRM_AIGPU_RESIDENCY_GET && op != DRM_AIGPU_RESIDENCY_CLEAR_MARKS;
  }
  case DRM_IOCTL_AIGPU_FAULT:
    return ((const struct drm_aigpu_fault *)payload)->operation != DRM_AIGPU_FAULT_GET;
  case DRM_IOCTL_AIGPU_QUEUE:
    return ((const struct drm_aigpu_queue *)payload)->operation != DRM_AIGPU_QUEUE_GET;
  case DRM_IOCTL_AIGPU_STEP:
    return ((const struct drm_aigpu_step *)payload)->attempted != 0;
  default:
    return true;
  }
}

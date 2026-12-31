// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

int ag_start(struct ag_device *device, const struct ag_pci_inventory *inventory,
             __u64 capabilities, __u16 vectors) {
  if (!vectors || vectors > AG_MAX_VECTORS || vectors > inventory->link.vectors) {
    return -EINVAL;
  }
  memset(device, 0, sizeof(*device));
  device->inventory = *inventory;
  device->inventory.link.active_vectors = vectors;
  device->capabilities = capabilities | DRM_AIGPU_CAP_EVENTS | DRM_AIGPU_CAP_SLICES;
  device->revision = 1;
  device->next_context = 1;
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
  default:
    return -ENOTTY;
  }
}

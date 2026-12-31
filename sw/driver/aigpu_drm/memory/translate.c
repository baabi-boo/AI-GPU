// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "memory.h"

static int ag_index(const struct ag_view *view, __u64 address, __u32 *index) {
  __u32 left = 0;
  __u32 right = view->count;

  while (left < right) {
    __u32 middle = left + (right - left) / 2;
    const struct ag_mapping *mapping = &view->entries[middle];

    if (address < mapping->address) {
      right = middle;
    } else if (address - mapping->address >= mapping->bytes) {
      left = middle + 1;
    } else {
      *index = middle;
      return 0;
    }
  }
  return -EFAULT;
}

static void ag_export_mapping(const struct ag_mapping *mapping, struct drm_aigpu_binding *record) {
  record->address = mapping->address;
  record->bytes = mapping->bytes;
  record->object = mapping->object->handle;
  record->offset = mapping->offset;
  record->operation = DRM_AIGPU_BIND_MAP;
  record->access = mapping->access;
}

int ag_translate_command(struct ag_file *file, struct drm_aigpu_translation *request) {
  struct ag_space *space;
  struct ag_walk walk;
  const struct ag_mapping *mapping;
  __u32 index = request->index;
  __u64 address = request->address;
  int rc;

  if (request->reserved || (request->access & ~AG_RW)
      || request->operation > DRM_AIGPU_VM_ADDRESS) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (request->revision != space->revision) {
    return -ESTALE;
  }
  if (request->operation == DRM_AIGPU_VM_INDEX) {
    if (request->access) {
      return -EINVAL;
    }
    if (!space->view || index >= space->view->count) {
      return -ENOENT;
    }
    address = space->view->entries[index].address;
  }
  rc = ag_walk_page(space, address, request->access, &walk);
  if (rc) {
    return rc;
  }
  if (request->operation == DRM_AIGPU_VM_ADDRESS) {
    rc = ag_index(space->view, address, &index);
    if (rc) {
      return -EUCLEAN;
    }
  }
  mapping = &space->view->entries[index];
  if (walk.object != mapping->object || walk.access != mapping->access
      || walk.offset != mapping->offset + (address - mapping->address)) {
    return -EUCLEAN;
  }
  ag_export_mapping(mapping, &request->mapping);
  request->address = address;
  request->index = index;
  request->offset = walk.offset;
  request->domain = walk.object->domain;
  request->version = walk.object->version;
  request->marks = ag_page_marks(&walk);
  return 0;
}

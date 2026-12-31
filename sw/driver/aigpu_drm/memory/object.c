// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../queue/internal.h"

int ag_open_space(struct ag_file *file, __u64 handle, struct ag_space **out) {
  struct ag_context *context;
  struct ag_space *space;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_MEMORY)) {
    return -EOPNOTSUPP;
  }
  if (!handle) {
    return -EINVAL;
  }
  context = ag_find_context(file, handle);
  if (!context) {
    return -ENOENT;
  }
  if (context->state != DRM_AIGPU_CONTEXT_READY) {
    return -EIO;
  }
  if (!context->space) {
    space = ag_zeroed(sizeof(*space));
    if (!space) {
      return -ENOMEM;
    }
    space->file = file;
    space->context = context;
    space->revision = 1;
    context->space = space;
  }
  *out = context->space;
  return 0;
}

int ag_space_query(struct ag_file *file, struct drm_aigpu_memory *request) {
  struct ag_space *space;
  int rc;

  if (request->reserved) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  request->revision = space->revision;
  request->local_bytes = space->local;
  request->system_bytes = space->system;
  request->virtual_bytes = space->view ? space->view->bytes : 0;
  request->max_object_bytes = AG_OBJECT_LIMIT;
  request->managed_bytes = space->managed;
  request->max_managed_bytes = AG_MANAGED_LIMIT;
  request->fault_count = space->fault_count;
  request->migrated_bytes = space->migrated_bytes;
  request->max_resident_bytes = AG_RESIDENT_LIMIT;
  request->max_virtual_bytes = AG_VIRTUAL_LIMIT;
  request->max_transfer_bytes = AG_TRANSFER_LIMIT;
  request->read_bytes = space->read_bytes;
  request->written_bytes = space->written_bytes;
  request->objects = space->object_count;
  request->mappings = space->view ? space->view->count : 0;
  request->table_pages = space->table ? space->table->count : 0;
  return 0;
}

struct ag_object *ag_object_find(struct ag_space *space, __u64 handle) {
  __u32 i;

  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    struct ag_object *object = space->objects[i];

    if (object && object->handle == handle) {
      return object;
    }
  }
  return NULL;
}

static int ag_capacity(struct ag_space *space, __u32 domain, __u64 bytes) {
  const struct drm_aigpu_reservation *reserved = &space->context->reservation;
  const struct ag_device *device = space->file->device;

  if (!bytes || !ag_page_aligned(bytes)) {
    return -EINVAL;
  }
  if (bytes > AG_OBJECT_LIMIT) {
    return -E2BIG;
  }
  if (domain == DRM_AIGPU_DOMAIN_MANAGED) {
    if (!(device->capabilities & DRM_AIGPU_CAP_MANAGED)) {
      return -EOPNOTSUPP;
    }
    if (bytes > AG_MANAGED_LIMIT - space->managed) {
      return -ENOSPC;
    }
  } else if (domain == DRM_AIGPU_DOMAIN_SYSTEM) {
    if (bytes > reserved->system_bytes - space->system) {
      return -EDQUOT;
    }
  } else if (domain == DRM_AIGPU_DOMAIN_LOCAL) {
    if (!(device->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL)) {
      return -EOPNOTSUPP;
    }
    if (bytes > reserved->local_bytes - space->local) {
      return -EDQUOT;
    }
  } else {
    return -EINVAL;
  }
  if (space->object_count == DRM_AIGPU_MAX_OBJECTS) {
    return -EMFILE;
  }
  if (domain != DRM_AIGPU_DOMAIN_MANAGED
      && (bytes > AG_RESIDENT_LIMIT - space->local - space->system
          || bytes > AG_DEVICE_LIMIT - device->resident_bytes)) {
    return -ENOSPC;
  }
  if (!device->next_object) {
    return -EOVERFLOW;
  }
  return 0;
}

static int ag_create_object(struct ag_space *space, const struct drm_aigpu_bo *request,
                            struct ag_object **out) {
  struct ag_device *device = space->file->device;
  struct ag_object *object;
  __u32 slot;
  int rc;

  if (request->handle) {
    return -EINVAL;
  }
  rc = ag_capacity(space, request->domain, request->bytes);
  if (rc) {
    return rc;
  }
  for (slot = 0; slot < DRM_AIGPU_MAX_OBJECTS; ++slot) {
    if (!space->objects[slot]) {
      break;
    }
  }
  if (slot == DRM_AIGPU_MAX_OBJECTS) {
    return -EUCLEAN;
  }
  object = ag_zeroed(sizeof(*object));
  if (!object) {
    return -ENOMEM;
  }
  if (request->domain == DRM_AIGPU_DOMAIN_MANAGED) {
    size_t pages = request->bytes / DRM_AIGPU_PAGE_BYTES;

    object->pages = ag_zeroed(pages * sizeof(*object->pages));
    rc = object->pages ? 0 : -ENOMEM;
  } else {
    rc = ag_storage_create(device, request->domain, request->bytes, &object->storage);
  }
  if (rc) {
    ag_delete(object);
    return rc;
  }
  object->handle = device->next_object++;
  object->version = 1;
  object->slot = slot;
  object->domain = request->domain;
  object->bytes = request->bytes;
  object->access = AG_RW;
  if (request->domain == DRM_AIGPU_DOMAIN_MANAGED) {
    space->managed += object->bytes;
  } else if (request->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
    space->system += object->bytes;
  } else {
    space->local += object->bytes;
  }
  space->objects[slot] = object;
  ++space->object_count;
  if (!object->pages) {
    device->resident_bytes += object->bytes;
  }
  *out = object;
  return 0;
}

static void ag_destroy_object(struct ag_space *space, struct ag_object *object) {
  if (object->pages) {
    ag_forget_managed(space, object);
  } else {
    if (object->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      space->system -= object->bytes;
    } else {
      space->local -= object->bytes;
    }
    space->file->device->resident_bytes -= object->bytes;
    ag_storage_release(&object->storage);
  }
  space->objects[object->slot] = NULL;
  --space->object_count;
  ag_delete(object);
}

static void ag_object_report(const struct ag_object *object, struct drm_aigpu_bo *request) {
  request->handle = object->handle;
  request->bytes = object->bytes;
  request->domain = object->domain;
  request->version = object->version;
  request->mapped_bytes = object->mapped;
  request->access = object->access;
}

int ag_object_command(struct ag_file *file, struct drm_aigpu_bo *request) {
  struct ag_space *space;
  struct ag_object *object;
  int rc;

  if (request->reserved || request->operation > DRM_AIGPU_BO_SEAL) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (request->operation == DRM_AIGPU_BO_CREATE) {
    rc = ag_create_object(space, request, &object);
    if (rc) {
      return rc;
    }
  } else {
    object = ag_object_find(space, request->handle);
    if (!object) {
      return -ENOENT;
    }
    if (request->operation == DRM_AIGPU_BO_DESTROY && object->mapped) {
      return -EBUSY;
    }
    if (request->operation == DRM_AIGPU_BO_SEAL) {
      if (object->writable) {
        return -EBUSY;
      }
      object->access = DRM_AIGPU_ACCESS_READ;
      if (space->fault.object == object->handle && (space->fault.access & DRM_AIGPU_ACCESS_WRITE)) {
        ag_complete_fault(space, false);
      }
    }
  }

  ag_object_report(object, request);
  if (request->operation == DRM_AIGPU_BO_DESTROY) {
    ag_destroy_object(space, object);
  }
  return 0;
}

void ag_clear_space(struct ag_context *context) {
  struct ag_space *space = context->space;
  __u32 i;

  if (!space) {
    return;
  }
  ag_queue_clear(space);
  if (space->table) {
    space->file->device->table_pages -= space->table->count;
    ag_table_destroy(space->table);
  }
  ag_delete(space->view);
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    if (space->objects[i]) {
      ag_destroy_object(space, space->objects[i]);
    }
  }
  context->space = NULL;
  ag_delete(space);
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "memory.h"

static int ag_append(struct ag_view *view, const struct ag_mapping *mapping) {
  if (!mapping->bytes) {
    return 0;
  }
  if (mapping->bytes > AG_VIRTUAL_LIMIT - view->bytes) {
    return -ENOSPC;
  }
  if (view->count) {
    struct ag_mapping *last = &view->entries[view->count - 1];

    if (last->address + last->bytes > mapping->address) {
      return -EEXIST;
    }
    if (last->address + last->bytes == mapping->address && last->object == mapping->object
        && last->offset + last->bytes == mapping->offset && last->access == mapping->access) {
      last->bytes += mapping->bytes;
      view->bytes += mapping->bytes;
      return 0;
    }
  }
  if (view->count == DRM_AIGPU_MAX_MAPPINGS) {
    return -ENOSPC;
  }
  view->entries[view->count++] = *mapping;
  view->bytes += mapping->bytes;
  return 0;
}

static int ag_map(struct ag_space *space, const struct ag_view *source, struct ag_view *destination,
                  const struct drm_aigpu_binding *action) {
  struct ag_object *object;
  struct ag_mapping proposed;
  __u32 i;
  int rc;

  if (!ag_permissions(action->access) || !ag_page_aligned(action->offset)) {
    return -EINVAL;
  }
  object = ag_object_find(space, action->object);
  if (!object) {
    return -ENOENT;
  }
  if (!ag_range_valid(action->offset, action->bytes, object->bytes)) {
    return -ERANGE;
  }
  if (action->access & ~object->access) {
    return -EACCES;
  }
  proposed.address = action->address;
  proposed.bytes = action->bytes;
  proposed.offset = action->offset;
  proposed.object = object;
  proposed.access = action->access;
  for (i = 0; i < source->count && source->entries[i].address < action->address; ++i) {
    rc = ag_append(destination, &source->entries[i]);
    if (rc) {
      return rc;
    }
  }
  rc = ag_append(destination, &proposed);
  if (rc) {
    return rc;
  }
  for (; i < source->count; ++i) {
    rc = ag_append(destination, &source->entries[i]);
    if (rc) {
      return rc;
    }
  }
  return 0;
}

static int ag_keep(struct ag_view *destination, const struct ag_mapping *entry,
                   __u64 begin, __u64 end, __u32 access) {
  struct ag_mapping fragment = *entry;

  fragment.address = begin;
  fragment.bytes = end - begin;
  fragment.offset += begin - entry->address;
  fragment.access = access;
  return ag_append(destination, &fragment);
}

static int ag_edit(const struct ag_view *source, struct ag_view *destination,
                   const struct drm_aigpu_binding *action) {
  __u64 cursor = action->address;
  __u64 end = cursor + action->bytes;
  bool protect = action->operation == DRM_AIGPU_BIND_PROTECT;
  __u32 i;

  if (action->object || action->offset || (protect ? !ag_permissions(action->access) : action->access != 0)) {
    return -EINVAL;
  }
  for (i = 0; i < source->count; ++i) {
    const struct ag_mapping *entry = &source->entries[i];
    __u64 after = entry->address + entry->bytes;
    __u64 stop;
    int rc;

    if (entry->address >= end || after <= action->address) {
      rc = ag_append(destination, entry);
      if (rc) {
        return rc;
      }
      continue;
    }
    if (entry->address > cursor) {
      return -EFAULT;
    }
    if (protect && (action->access & ~entry->object->access)) {
      return -EACCES;
    }
    stop = after < end ? after : end;
    rc = ag_keep(destination, entry, entry->address, cursor, entry->access);
    if (!rc && protect) {
      rc = ag_keep(destination, entry, cursor, stop, action->access);
    }
    if (!rc) {
      rc = ag_keep(destination, entry, stop, after, entry->access);
    }
    if (rc) {
      return rc;
    }
    cursor = stop;
  }
  return cursor == end ? 0 : -EFAULT;
}

static int ag_apply_action(struct ag_space *space, const struct ag_view *source,
                           struct ag_view *destination, const struct drm_aigpu_binding *action) {
  if (!ag_user_range(action->address, action->bytes) || !ag_page_aligned(action->address)
      || !ag_page_aligned(action->bytes)) {
    return -EINVAL;
  }
  destination->count = 0;
  destination->bytes = 0;
  switch (action->operation) {
  case DRM_AIGPU_BIND_MAP:
    return ag_map(space, source, destination, action);
  case DRM_AIGPU_BIND_UNMAP:
  case DRM_AIGPU_BIND_PROTECT:
    return ag_edit(source, destination, action);
  default:
    return -EINVAL;
  }
}

static void ag_publish_table(struct ag_space *space, struct ag_view *view, struct ag_table *table) {
  struct ag_device *device = space->file->device;
  __u32 i;

  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    if (space->objects[i]) {
      space->objects[i]->mapped = 0;
      space->objects[i]->writable = 0;
    }
  }
  for (i = 0; i < view->count; ++i) {
    struct ag_mapping *mapping = &view->entries[i];

    mapping->object->mapped += mapping->bytes;
    if (mapping->access & DRM_AIGPU_ACCESS_WRITE) {
      mapping->object->writable += mapping->bytes;
    }
  }
  if (space->table) {
    device->table_pages -= space->table->count;
    ag_table_destroy(space->table);
  }
  if (table) {
    device->table_pages += table->count;
  }
  if (space->fault.revision) {
    ag_complete_fault(space, false);
  }
  ag_delete(space->view);
  space->view = view;
  space->table = table;
  ++space->revision;
}

static int ag_stage(struct ag_space *space, const struct drm_aigpu_bind *request) {
  struct ag_view *source = ag_zeroed(sizeof(*source));
  struct ag_view *destination = ag_zeroed(sizeof(*destination));
  struct ag_table *table;
  __u32 limit;
  __u32 i;
  int rc;

  if (!source || !destination) {
    rc = -ENOMEM;
    goto out;
  }
  if (space->view) {
    *source = *space->view;
  }
  for (i = 0; i < request->count; ++i) {
    struct ag_view *temporary;

    rc = ag_apply_action(space, source, destination, &request->actions[i]);
    if (rc) {
      goto out;
    }
    temporary = destination;
    destination = source;
    source = temporary;
  }
  limit = AG_TABLE_DEVICE_LIMIT - space->file->device->table_pages;
  if (space->table) {
    limit += space->table->count;
  }
  rc = ag_table_build(source, limit, &table);
  if (!rc) {
    ag_publish_table(space, source, table);
    source = NULL;
  }
out:
  ag_delete(source);
  ag_delete(destination);
  return rc;
}

int ag_bind_command(struct ag_file *file, struct drm_aigpu_bind *request) {
  const struct drm_aigpu_binding empty = {0};
  struct ag_space *space;
  __u32 i;
  int rc;

  if (request->reserved || !request->count || request->count > DRM_AIGPU_MAX_BINDS) {
    return -EINVAL;
  }
  for (i = request->count; i < DRM_AIGPU_MAX_BINDS; ++i) {
    if (memcmp(&request->actions[i], &empty, sizeof(empty))) {
      return -EINVAL;
    }
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  if (request->revision != space->revision) {
    return -ESTALE;
  }
  if (space->revision == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  rc = ag_stage(space, request);
  if (!rc) {
    request->revision = space->revision;
  }
  return rc;
}

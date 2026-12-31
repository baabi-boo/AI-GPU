// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../queue/internal.h"
#include "../tier/internal.h"

struct ag_totals {
  __u64 resident;
  __u64 saved;
  __u64 encoded;
  __u32 pages;
};

static bool ag_valid_object(const struct ag_object *object, __u32 slot) {
  if (!object->handle
      || !object->version || object->slot != slot || !ag_permissions(object->access)
      || !object->bytes || object->bytes > AG_OBJECT_LIMIT || !ag_page_aligned(object->bytes)) {
    return false;
  }
  if (object->pages) {
    return object->domain == DRM_AIGPU_DOMAIN_MANAGED && !object->storage.data && !object->storage.owner;
  }
  return object->storage.data && object->storage.owner
      && (object->domain == DRM_AIGPU_DOMAIN_SYSTEM || object->domain == DRM_AIGPU_DOMAIN_LOCAL);
}

static bool ag_valid_pages(const struct ag_object *object, __u64 *local, __u64 *system) {
  __u32 i;

  for (i = 0; i < object->bytes / DRM_AIGPU_PAGE_BYTES; ++i) {
    const struct ag_page *page = &object->pages[i];

    if (!page->domain) {
      if (page->storage.data || page->storage.owner || page->marks) {
        return false;
      }
      continue;
    }
    if (!page->storage.data || !page->storage.owner || page->marks == DRM_AIGPU_MARK_DIRTY
        || (page->marks & ~(DRM_AIGPU_MARK_DIRTY | DRM_AIGPU_MARK_ACCESSED))) {
      return false;
    }
    if (page->domain == DRM_AIGPU_DOMAIN_LOCAL) {
      *local += DRM_AIGPU_PAGE_BYTES;
    } else if (page->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      *system += DRM_AIGPU_PAGE_BYTES;
    } else {
      return false;
    }
  }
  return true;
}

static bool ag_valid_charges(const struct ag_space *space) {
  const struct drm_aigpu_reservation *reserved = &space->context->reservation;
  __u64 local = 0;
  __u64 managed = 0;
  __u64 system = 0;
  __u32 count = 0;
  __u32 i;

  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    const struct ag_object *object = space->objects[i];

    if (!object) {
      continue;
    }
    if (!ag_valid_object(object, i)) {
      return false;
    }
    if (object->pages) {
      if (!ag_valid_pages(object, &local, &system)) {
        return false;
      }
      managed += object->bytes;
    } else if (object->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      system += object->bytes;
    } else {
      local += object->bytes;
    }
    ++count;
  }
  return count == space->object_count && local == space->local && system == space->system
      && managed == space->managed && managed <= AG_MANAGED_LIMIT
      && local <= reserved->local_bytes && system <= reserved->system_bytes
      && local + system <= AG_RESIDENT_LIMIT;
}

static bool ag_valid_mapping(const struct ag_space *space, const struct ag_mapping *mapping) {
  const struct ag_object *object = mapping->object;
  __u64 offset;

  if (!object || object->slot >= DRM_AIGPU_MAX_OBJECTS || space->objects[object->slot] != object
      || !ag_permissions(mapping->access) || (mapping->access & ~object->access)
      || !ag_page_aligned(mapping->address) || !ag_page_aligned(mapping->offset)
      || !ag_page_aligned(mapping->bytes) || !ag_user_range(mapping->address, mapping->bytes)
      || !ag_range_valid(mapping->offset, mapping->bytes, object->bytes)) {
    return false;
  }
  for (offset = 0; offset < mapping->bytes; offset += DRM_AIGPU_PAGE_BYTES) {
    struct ag_walk walk;

    if (ag_walk_page(space, mapping->address + offset, mapping->access, &walk)
        || walk.object != object || walk.access != mapping->access
        || walk.offset != mapping->offset + offset || ag_page_marks(&walk) == DRM_AIGPU_MARK_DIRTY) {
      return false;
    }
  }
  return true;
}

static bool ag_valid_view(const struct ag_space *space) {
  __u64 mapped[DRM_AIGPU_MAX_OBJECTS] = {0};
  __u64 writable[DRM_AIGPU_MAX_OBJECTS] = {0};
  const struct ag_view *view = space->view;
  __u64 total = 0;
  __u64 previous = 0;
  __u32 i;

  if (view && view->count > DRM_AIGPU_MAX_MAPPINGS) {
    return false;
  }
  if ((view && view->count) != (space->table != NULL)) {
    return false;
  }
  if (space->table) {
    if (!space->table->count || space->table->count > AG_TABLE_LIMIT) {
      return false;
    }
    for (i = 0; i < space->table->count; ++i) {
      if (!space->table->nodes[i]) {
        return false;
      }
    }
  }
  for (i = 0; view && i < view->count; ++i) {
    const struct ag_mapping *mapping = &view->entries[i];
    __u32 slot;

    if (mapping->address < previous || !ag_valid_mapping(space, mapping)) {
      return false;
    }
    slot = mapping->object->slot;
    previous = mapping->address + mapping->bytes;
    mapped[slot] += mapping->bytes;
    if (mapping->access & DRM_AIGPU_ACCESS_WRITE) {
      writable[slot] += mapping->bytes;
    }
    total += mapping->bytes;
  }
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    const struct ag_object *object = space->objects[i];

    if (object && (object->mapped != mapped[i] || object->writable != writable[i])) {
      return false;
    }
  }
  return total <= AG_VIRTUAL_LIMIT && (!view || view->bytes == total);
}

static bool ag_valid_fault(const struct ag_space *space) {
  const struct ag_fault *fault = &space->fault;
  __u32 i;

  if (!fault->ticket) {
    return true;
  }
  if (fault->ticket != space->fault_count || !ag_page_aligned(fault->offset)
      || (fault->revision && fault->revision != space->revision)
      || !fault->work.revision || fault->work.revision > space->revision
      || fault->work.operation > DRM_AIGPU_TRANSFER_FILL || !fault->work.bytes
      || fault->work.bytes > AG_TRANSFER_LIMIT) {
    return false;
  }
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    const struct ag_object *object = space->objects[i];

    if (object && object->handle == fault->object) {
      return object->pages && fault->offset < object->bytes
          && !object->pages[fault->offset / DRM_AIGPU_PAGE_BYTES].domain;
    }
  }
  return false;
}

static bool ag_valid_space(const struct ag_file *file, const struct ag_context *context,
                           struct ag_totals *totals) {
  const struct ag_space *space = context->space;

  if (!space) {
    return true;
  }
  if (!context->handle || !space->revision || space->context != context || space->file != file
      || !ag_valid_charges(space) || !ag_valid_view(space) || !ag_valid_fault(space)
      || !ag_cache_valid(space) || ag_queue_verify(space)) {
    return false;
  }
  totals->saved += space->cache.saved_bytes;
  totals->encoded += space->cache.encoded_bytes;
  totals->resident += space->local + space->system;
  totals->pages += space->table ? space->table->count : 0;
  return totals->resident <= AG_DEVICE_LIMIT && totals->pages <= AG_TABLE_DEVICE_LIMIT
      && totals->saved <= AG_SAVED_DEVICE_LIMIT && totals->encoded <= AG_ENCODED_DEVICE_LIMIT;
}

int ag_memory_verify(const struct ag_device *device) {
  struct ag_totals totals = {0};
  const struct ag_file *file;

  for (file = device->files; file; file = file->next) {
    __u32 i;

    for (i = 0; i < DRM_AIGPU_MAX_CONTEXTS; ++i) {
      if (!ag_valid_space(file, &file->contexts[i], &totals)) {
        return -EUCLEAN;
      }
    }
  }
  if (totals.resident != device->resident_bytes || totals.pages != device->table_pages
      || totals.saved != device->saved_bytes || totals.encoded != device->encoded_bytes) {
    return -EUCLEAN;
  }
  return 0;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "../tier/internal.h"

struct ag_movement {
  __u64 local;
  __u64 system;
  __u64 migrated;
  __u64 committed;
  __u64 discarded;
  bool discarded_saved;
};

void ag_release_resident(struct ag_space *space, struct ag_page *page) {
  if (!page->domain) {
    return;
  }
  if (page->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
    space->system -= DRM_AIGPU_PAGE_BYTES;
  } else {
    space->local -= DRM_AIGPU_PAGE_BYTES;
  }
  space->file->device->resident_bytes -= DRM_AIGPU_PAGE_BYTES;
  ag_storage_release(&page->storage);
  page->domain = 0;
  page->marks = 0;
}

void ag_forget_managed(struct ag_space *space, struct ag_object *object) {
  __u32 i;

  if (space->fault.object == object->handle) {
    ag_complete_fault(space, false);
  }
  for (i = 0; i < object->bytes / DRM_AIGPU_PAGE_BYTES; ++i) {
    struct ag_page *page = &object->pages[i];

    if (page->saved) {
      ag_drop_saved(space, page, false);
    } else {
      ag_release_resident(space, page);
    }
  }
  ag_delete(object->pages);
  space->managed -= object->bytes;
}

static int ag_check_movement(const struct ag_space *space, const struct ag_object *object,
                             __u32 first, __u32 pages, __u32 domain, struct ag_movement *after) {
  const struct drm_aigpu_reservation *limit = &space->context->reservation;
  const struct ag_device *device = space->file->device;
  __u32 i;

  if (domain == DRM_AIGPU_DOMAIN_LOCAL && !(device->capabilities & DRM_AIGPU_CAP_LOCAL_MODEL)) {
    return -EOPNOTSUPP;
  }
  if (!domain && !(object->access & DRM_AIGPU_ACCESS_WRITE)) {
    return -EACCES;
  }
  after->system = space->system;
  after->local = space->local;
  for (i = 0; i < pages; ++i) {
    __u32 old = object->pages[first + i].domain;

    if (old == domain) {
      if (!domain && object->pages[first + i].saved) {
        after->discarded_saved = true;
      }
      continue;
    }
    if (old == DRM_AIGPU_DOMAIN_LOCAL) {
      after->local -= DRM_AIGPU_PAGE_BYTES;
    } else if (old == DRM_AIGPU_DOMAIN_SYSTEM) {
      after->system -= DRM_AIGPU_PAGE_BYTES;
    }
    if (domain == DRM_AIGPU_DOMAIN_LOCAL) {
      after->local += DRM_AIGPU_PAGE_BYTES;
    } else if (domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      after->system += DRM_AIGPU_PAGE_BYTES;
    }
    if (!old) {
      after->committed += DRM_AIGPU_PAGE_BYTES;
    } else if (domain) {
      after->migrated += DRM_AIGPU_PAGE_BYTES;
    } else {
      after->discarded += DRM_AIGPU_PAGE_BYTES;
    }
  }
  if ((after->discarded || after->discarded_saved) && object->version == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  if (after->system > limit->system_bytes || after->local > limit->local_bytes) {
    return -EDQUOT;
  }
  if (after->system + after->local > AG_RESIDENT_LIMIT
      || after->committed > AG_DEVICE_LIMIT - device->resident_bytes) {
    return -ENOSPC;
  }
  return 0;
}

static int ag_prepare_pages(struct ag_space *space, struct ag_page *source,
                            __u32 count, __u32 domain, struct ag_backing *targets) {
  __u32 i;

  for (i = 0; i < count; ++i) {
    int rc;

    if (source[i].domain == domain) {
      continue;
    }
    rc = ag_storage_create(space->file->device, domain, DRM_AIGPU_PAGE_BYTES, &targets[i]);
    if (!rc && source[i].saved) {
      rc = ag_snapshot_decode(source[i].saved, targets[i].data);
    }
    if (rc) {
      ++i;
      while (i) {
        --i;
        if (targets[i].owner) {
          ag_storage_release(&targets[i]);
        }
      }
      return rc;
    }
    if (source[i].domain) {
      memcpy(targets[i].data, source[i].storage.data, DRM_AIGPU_PAGE_BYTES);
    }
  }
  return 0;
}

static void ag_install_pages(struct ag_space *space, struct ag_page *source,
                             struct ag_backing *targets, __u32 count, __u32 domain) {
  __u32 i;

  for (i = 0; i < count; ++i) {
    if (source[i].saved) {
      ag_drop_saved(space, &source[i], domain != 0);
    }
    if (!domain) {
      source[i].stamp = 0;
    }
    if (source[i].domain == domain) {
      continue;
    }
    if (source[i].domain) {
      ag_storage_release(&source[i].storage);
    }
    source[i].domain = domain;
    if (domain) {
      source[i].storage = targets[i];
    } else {
      source[i].marks = 0;
    }
  }
}

/* A domain of zero is an explicit discard. Never discard pages as an
 * allocation fallback. Migration retains logical contents and version. */
int ag_set_residency(struct ag_space *space, struct ag_object *object, __u64 offset,
                     __u64 bytes, __u32 domain) {
  struct ag_movement movement = {0};
  struct ag_backing *targets = NULL;
  struct ag_page *source;
  __u32 first, count;
  int rc;

  if (!object->pages || !ag_page_aligned(offset) || !ag_page_aligned(bytes)
      || !ag_range_valid(offset, bytes, object->bytes)
      || bytes > DRM_AIGPU_RESIDENCY_PAGES * DRM_AIGPU_PAGE_BYTES
      || (domain && domain != DRM_AIGPU_DOMAIN_SYSTEM && domain != DRM_AIGPU_DOMAIN_LOCAL)) {
    return -EINVAL;
  }
  first = offset / DRM_AIGPU_PAGE_BYTES;
  count = bytes / DRM_AIGPU_PAGE_BYTES;
  rc = ag_check_movement(space, object, first, count, domain, &movement);
  if (rc) {
    return rc;
  }

  source = object->pages + first;
  if (domain && (movement.committed || movement.migrated)) {
    targets = ag_zeroed(count * sizeof(*targets));
    if (!targets) {
      return -ENOMEM;
    }
    rc = ag_prepare_pages(space, source, count, domain, targets);
    if (rc) {
      ag_delete(targets);
      return rc;
    }
  }
  ag_install_pages(space, source, targets, count, domain);
  ag_delete(targets);
  space->local = movement.local;
  space->system = movement.system;
  space->file->device->resident_bytes += movement.committed;
  space->file->device->resident_bytes -= movement.discarded;
  space->migrated_bytes = ag_saturate_add(space->migrated_bytes, movement.migrated);
  if (movement.discarded || movement.discarded_saved) {
    ++object->version;
  }
  if (space->fault.object == object->handle && space->fault.offset >= offset
      && space->fault.offset - offset < bytes) {
    ag_complete_fault(space, domain != 0);
  }
  return 0;
}

static void ag_report_pages(struct ag_object *object, struct drm_aigpu_residency *request) {
  __u32 first = request->offset / DRM_AIGPU_PAGE_BYTES;
  __u32 count = request->bytes / DRM_AIGPU_PAGE_BYTES;
  __u32 i;

  request->version = object->version;
  memset(request->system, 0, sizeof(request->system));
  memset(request->local, 0, sizeof(request->local));
  memset(request->accessed, 0, sizeof(request->accessed));
  memset(request->dirty, 0, sizeof(request->dirty));
  for (i = 0; i < count; ++i) {
    struct ag_page *page = &object->pages[first + i];
    __u64 bit = 1ULL << (i % 64);

    if (page->domain == DRM_AIGPU_DOMAIN_SYSTEM) {
      request->system[i / 64] |= bit;
    } else if (page->domain == DRM_AIGPU_DOMAIN_LOCAL) {
      request->local[i / 64] |= bit;
    }
    if (page->marks & DRM_AIGPU_MARK_ACCESSED) {
      request->accessed[i / 64] |= bit;
    }
    if (page->marks & DRM_AIGPU_MARK_DIRTY) {
      request->dirty[i / 64] |= bit;
    }
    if (request->operation == DRM_AIGPU_RESIDENCY_CLEAR_MARKS) {
      page->marks = 0;
    }
  }
}

int ag_residency_command(struct ag_file *file, struct drm_aigpu_residency *request) {
  struct ag_space *space;
  struct ag_object *object;
  int rc;

  if (request->operation > DRM_AIGPU_RESIDENCY_CLEAR_MARKS
      || (request->operation == DRM_AIGPU_RESIDENCY_PREFETCH) != (request->domain != 0)
      || !ag_page_aligned(request->offset) || !ag_page_aligned(request->bytes)
      || request->bytes > DRM_AIGPU_RESIDENCY_PAGES * DRM_AIGPU_PAGE_BYTES) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  object = ag_object_find(space, request->object);
  if (!object) {
    return -ENOENT;
  }
  if (!object->pages || !ag_range_valid(request->offset, request->bytes, object->bytes)) {
    return -EINVAL;
  }
  if (request->version && request->version != object->version) {
    return -ESTALE;
  }
  if (request->operation == DRM_AIGPU_RESIDENCY_PREFETCH
      || request->operation == DRM_AIGPU_RESIDENCY_DISCARD) {
    rc = ag_set_residency(space, object, request->offset, request->bytes, request->domain);
    if (rc) {
      return rc;
    }
  }
  ag_report_pages(object, request);
  return 0;
}

// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "memory.h"

/* Resolve both spans under the device mutex before touching any bytes,
 * counters, access bits or object versions. Retain the translated pages
 * until commit so a late protection fault cannot expose a partial copy. */
struct ag_piece {
  struct ag_walk walk;
  struct ag_page *managed;
  __u8 *data;
  size_t bytes;
};

struct ag_path {
  struct ag_piece direct;
  struct ag_piece *pieces;
  size_t count;
  __u64 objects;
  __u64 version;
  bool managed;
};

static bool ag_range_empty(const struct drm_aigpu_range *range) {
  return !range->object && !range->offset && !range->version;
}

static int ag_validate_transfer(const struct drm_aigpu_transfer *request) {
  if (!request->bytes || request->bytes > AG_TRANSFER_LIMIT) {
    return -EINVAL;
  }
  if (request->operation != DRM_AIGPU_TRANSFER_FILL && request->width) {
    return -EINVAL;
  }
  switch (request->operation) {
  case DRM_AIGPU_TRANSFER_UPLOAD:
    if (!ag_range_empty(&request->source) || request->bytes > sizeof(request->data)) {
      return -EINVAL;
    }
    break;
  case DRM_AIGPU_TRANSFER_DOWNLOAD:
    if (!ag_range_empty(&request->destination) || request->bytes > sizeof(request->data)) {
      return -EINVAL;
    }
    break;
  case DRM_AIGPU_TRANSFER_COPY:
    break;
  case DRM_AIGPU_TRANSFER_FILL:
    if (!ag_range_empty(&request->source) || !request->width || request->width > 16
        || (request->width & (request->width - 1)) || (request->bytes & (request->width - 1))) {
      return -EINVAL;
    }
    break;
  default:
    return -EINVAL;
  }
  return 0;
}

int ag_object_path(struct ag_space *space, const struct drm_aigpu_range *range,
                   __u64 bytes, __u32 access, struct ag_object **out) {
  struct ag_object *object = ag_object_find(space, range->object);

  if (!object) {
    return -ENOENT;
  }
  if (range->version && range->version != object->version) {
    return -ESTALE;
  }
  if (!ag_range_valid(range->offset, bytes, object->bytes)) {
    return -ERANGE;
  }
  if (access & ~object->access) {
    return -EACCES;
  }
  *out = object;
  return 0;
}

static int ag_resolve_piece(struct ag_space *space, struct ag_piece *piece, struct ag_object *direct,
                            __u64 start, __u32 access) {
  struct ag_walk *walk = &piece->walk;
  int rc;

  if (direct) {
    walk->object = direct;
    walk->offset = start;
    walk->access = direct->access;
  } else {
    rc = ag_walk_page(space, start, access, walk);
    if (rc) {
      return rc;
    }
  }
  if ((access & DRM_AIGPU_ACCESS_WRITE) && walk->object->version == AG_MAX_U64) {
    return -EOVERFLOW;
  }
  if (walk->object->pages) {
    piece->managed = &walk->object->pages[walk->offset / DRM_AIGPU_PAGE_BYTES];
    if (!piece->managed->domain) {
      return ag_raise_fault(space, walk->object, walk->offset, direct ? 0 : start, access);
    }
    piece->data = piece->managed->storage.data + walk->offset % DRM_AIGPU_PAGE_BYTES;
  } else {
    piece->data = walk->object->storage.data + walk->offset;
  }
  return 0;
}

static int ag_resolve_path(struct ag_space *space, const struct drm_aigpu_range *range,
                           __u64 bytes, __u32 access, struct ag_path *path) {
  struct ag_object *direct = NULL;
  __u64 start = range->offset;
  __u64 end = start + bytes;
  size_t pages;
  int rc;

  if (range->object) {
    rc = ag_object_path(space, range, bytes, access, &direct);
    if (rc) {
      return rc;
    }
    path->version = direct->version;
  } else {
    if (range->version && range->version != space->revision) {
      return -ESTALE;
    }
    if (!ag_user_range(start, bytes)) {
      return -EFAULT;
    }
    path->version = space->revision;
  }
  pages = direct && !direct->pages ? 1
        : 1 + (end - 1) / DRM_AIGPU_PAGE_BYTES - start / DRM_AIGPU_PAGE_BYTES;
  path->pieces = pages == 1 ? &path->direct : ag_zeroed(pages * sizeof(*path->pieces));
  if (!path->pieces) {
    return -ENOMEM;
  }
  while (start < end) {
    struct ag_piece *piece = &path->pieces[path->count++];
    size_t left = pages == 1 ? bytes : DRM_AIGPU_PAGE_BYTES - start % DRM_AIGPU_PAGE_BYTES;

    rc = ag_resolve_piece(space, piece, direct, start, access);
    if (rc) {
      return rc;
    }
    path->managed |= piece->managed != NULL;
    path->objects |= 1ULL << piece->walk.object->slot;
    piece->bytes = end - start < left ? end - start : left;
    start += piece->bytes;
  }
  return 0;
}

static void ag_clear_path(struct ag_path *path) {
  if (path->pieces != &path->direct) {
    ag_delete(path->pieces);
  }
}

static void ag_collect(const struct ag_path *path, __u8 *bytes, __u64 stamp) {
  size_t i;

  for (i = 0; i < path->count; ++i) {
    const struct ag_piece *piece = &path->pieces[i];
    const struct ag_walk *walk = &piece->walk;

    memcpy(bytes, piece->data, piece->bytes);
    if (piece->managed) {
      piece->managed->stamp = stamp;
      piece->managed->marks |= DRM_AIGPU_MARK_ACCESSED;
    }
    if (walk->entry) {
      ag_mark_page(walk, false);
    }
    bytes += piece->bytes;
  }
}

/* A fill may start at the final byte of a page. Carry the pattern
 * phase into each destination fragment and expand it by doubling. */
static void ag_repeat(__u8 *destination, size_t bytes, const __u8 *pattern,
                      size_t width, size_t phase) {
  size_t filled = 0;

  while (filled < bytes && filled < width) {
    destination[filled] = pattern[(phase + filled) & (width - 1)];
    ++filled;
  }
  while (filled < bytes) {
    size_t count = bytes - filled < filled ? bytes - filled : filled;

    memcpy(destination + filled, destination, count);
    filled += count;
  }
}

static void ag_scatter(struct ag_space *space, const struct ag_path *path, const __u8 *bytes,
                       size_t width) {
  size_t position = 0;
  size_t i;

  for (i = 0; i < path->count; ++i) {
    const struct ag_piece *piece = &path->pieces[i];
    const struct ag_walk *walk = &piece->walk;
    __u8 *destination = piece->data;

    if (width) {
      ag_repeat(destination, piece->bytes, bytes, width, position);
    } else {
      memcpy(destination, bytes + position, piece->bytes);
    }
    if (piece->managed) {
      piece->managed->stamp = space->cache.stamp;
      piece->managed->marks |= DRM_AIGPU_MARK_ACCESSED | DRM_AIGPU_MARK_DIRTY;
    }
    if (walk->entry) {
      ag_mark_page(walk, true);
    }
    position += piece->bytes;
  }
  for (i = 0; i < DRM_AIGPU_MAX_OBJECTS; ++i) {
    if (path->objects & (1ULL << i)) {
      ++space->objects[i]->version;
    }
  }
}

static int ag_execute_transfer(struct ag_space *space, struct drm_aigpu_transfer *request,
                               const struct ag_path *source, const struct ag_path *destination) {
  __u8 *bytes = request->data;

  if (request->operation == DRM_AIGPU_TRANSFER_COPY) {
    bytes = ag_zeroed(request->bytes);
    if (!bytes) {
      return -ENOMEM;
    }
  } else if (request->operation == DRM_AIGPU_TRANSFER_DOWNLOAD) {
    memset(bytes, 0, sizeof(request->data));
  }
  if (source->managed || destination->managed) {
    space->cache.stamp = ag_saturate_add(space->cache.stamp, 1);
  }
  if (source->count) {
    ag_collect(source, bytes, space->cache.stamp);
    space->read_bytes = ag_saturate_add(space->read_bytes, request->bytes);
    request->source.version = source->version;
  }
  if (destination->count) {
    ag_scatter(space, destination, bytes, request->width);
    space->written_bytes = ag_saturate_add(space->written_bytes, request->bytes);
    request->destination.version = destination->version + (request->destination.object != 0);
  }
  if (bytes != request->data) {
    ag_delete(bytes);
  }
  return 0;
}

int ag_transfer(struct ag_space *space, struct drm_aigpu_transfer *request) {
  struct ag_path source = {0};
  struct ag_path destination = {0};
  bool outstanding = space->fault.ticket != 0;
  int rc = ag_validate_transfer(request);

  if (rc) {
    return rc;
  }
  if (request->operation == DRM_AIGPU_TRANSFER_DOWNLOAD
      || request->operation == DRM_AIGPU_TRANSFER_COPY) {
    rc = ag_resolve_path(space, &request->source, request->bytes, DRM_AIGPU_ACCESS_READ, &source);
  }
  if (!rc && request->operation != DRM_AIGPU_TRANSFER_DOWNLOAD) {
    rc = ag_resolve_path(space, &request->destination, request->bytes, DRM_AIGPU_ACCESS_WRITE,
                         &destination);
  }
  if (!rc) {
    rc = ag_execute_transfer(space, request, &source, &destination);
  } else if (!outstanding && rc == -EAGAIN && space->fault.ticket) {
    struct ag_fault_work *work = &space->fault.work;

    work->operation = request->operation;
    work->revision = space->revision;
    work->source = request->source;
    work->destination = request->destination;
    work->bytes = request->bytes;
  }
  ag_clear_path(&source);
  ag_clear_path(&destination);
  return rc;
}

int ag_transfer_command(struct ag_file *file, struct drm_aigpu_transfer *request) {
  struct ag_space *space;
  int rc = ag_open_space(file, request->context, &space);

  return rc ? rc : ag_transfer(space, request);
}

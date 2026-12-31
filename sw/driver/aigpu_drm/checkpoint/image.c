// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "internal.h"

#if DRM_AIGPU_IMAGE_LINES != 64 || DRM_AIGPU_IMAGE_LINE_BYTES != 64 || DRM_AIGPU_IMAGE_WORD_BYTES != 4
#error "Checkpoint layout must agree with the private tier line codec"
#endif

static int ag_record_block(const struct ag_saved *saved, struct drm_aigpu_block *block) {
  if (!ag_snapshot_valid(saved) || saved->bytes > sizeof(block->data)) {
    return -EUCLEAN;
  }
  memset(block, 0, sizeof(*block));
  block->literal = saved->literal;
  block->repeated = saved->repeated;
  block->bytes = saved->bytes;
  memcpy(block->data, saved->data, saved->bytes);
  return 0;
}

int ag_encode_block(const __u8 *page, struct drm_aigpu_block *block) {
  struct ag_saved *snapshot;
  int rc = ag_snapshot_encode(page, &snapshot);

  if (rc) {
    return rc;
  }
  rc = ag_record_block(snapshot, block);
  ag_delete(snapshot);
  return rc;
}

static int ag_managed_image(const struct ag_object *object, struct drm_aigpu_page_image *image) {
  const struct ag_page *page = object->pages + image->range.offset / DRM_AIGPU_PAGE_BYTES;

  ag_page_receipt(page, &image->page);
  if (!ag_receipt_valid(&image->page, image->stamp)) {
    return -EUCLEAN;
  }
  if (page->saved) {
    return ag_record_block(page->saved, &image->block);
  }
  if (page->domain) {
    return ag_encode_block(page->storage.data, &image->block);
  }
  memset(&image->block, 0, sizeof(image->block));
  return 0;
}

int ag_image_command(struct ag_file *file, struct drm_aigpu_page_image *request) {
  struct ag_space *space;
  struct ag_object *object;
  int rc;

  if (!(file->device->capabilities & DRM_AIGPU_CAP_PAGE_IMAGE)) {
    return -EOPNOTSUPP;
  }
  if (!request->range.object || !ag_page_aligned(request->range.offset)) {
    return -EINVAL;
  }
  rc = ag_open_space(file, request->context, &space);
  if (rc) {
    return rc;
  }
  rc = ag_object_path(space, &request->range, DRM_AIGPU_PAGE_BYTES, DRM_AIGPU_ACCESS_READ, &object);
  if (rc) {
    return rc;
  }
  request->range.version = object->version;
  request->object_bytes = object->bytes;
  request->stamp = space->cache.stamp;
  request->domain = object->domain;
  request->access = object->access;
  if (object->pages) {
    return ag_managed_image(object, request);
  }
  memset(&request->page, 0, sizeof(request->page));
  request->page.domain = object->domain;
  return ag_encode_block(object->storage.data + request->range.offset, &request->block);
}

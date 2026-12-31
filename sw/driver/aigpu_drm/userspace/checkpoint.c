// SPDX-License-Identifier: Apache-2.0
#include "internal.h"
#include <aigpu/checkpoint.h>
#include <stdbool.h>
#include "../tier/rules.h"

#include <stdint.h>

static bool ag_image_response(const struct drm_aigpu_page_image *image,
                              const struct drm_aigpu_range *range, __u64 context) {
  const struct drm_aigpu_page *page = &image->page;
  const struct drm_aigpu_block *block = &image->block;

  if (image->context != context || image->range.object != range->object
      || image->range.offset != range->offset || !image->range.version
      || (range->version && range->version != image->range.version)
      || image->object_bytes % DRM_AIGPU_PAGE_BYTES || range->offset >= image->object_bytes
      || !(image->access & DRM_AIGPU_ACCESS_READ)
      || image->access & ~(DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE)
      || !ag_receipt_valid(page, image->stamp) || ag_check_block(block)) {
    return false;
  }
  if (image->domain == DRM_AIGPU_DOMAIN_MANAGED) {
    if (page->saved) {
      return page->encoded == block->bytes;
    }
    return page->domain || !block->bytes;
  }
  return image->domain == page->domain && ag_tier_domain(page->domain)
      && !page->stamp && !page->advice.flags && !page->advice.priority && !page->advice.preferred;
}

int ag_export_page(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                   struct drm_aigpu_page_image *out) {
  struct drm_aigpu_page_image image = { .context = context, .range = range };
  int rc;

  if (!context || !range.object || range.offset % DRM_AIGPU_PAGE_BYTES || !out) {
    return -EINVAL;
  }
  rc = ag_submit(endpoint, DRM_IOCTL_AIGPU_PAGE_IMAGE, &image, sizeof(image));
  if (rc) {
    return rc;
  }
  if (!ag_image_response(&image, &range, context)) {
    return -EPROTO;
  }
  *out = image;
  return 0;
}

int ag_inspect_bytes(const struct ag_endpoint *endpoint, __u64 context, struct drm_aigpu_range range,
                     void *data, size_t bytes, struct ag_progress *progress) {
  struct drm_aigpu_page_image image;
  __u8 scratch[DRM_AIGPU_PAGE_BYTES];
  __u8 *output = data;
  __u64 object_bytes = 0;
  __u32 domain = 0;
  size_t offset;

  if (!progress) {
    return -EINVAL;
  }
  *progress = (struct ag_progress){0};
  if (!output || !bytes || bytes > PTRDIFF_MAX || range.offset > UINT64_MAX - bytes) {
    return -EINVAL;
  }
  offset = range.offset % DRM_AIGPU_PAGE_BYTES;
  range.offset -= offset;
  while (progress->completed < bytes) {
    size_t count = DRM_AIGPU_PAGE_BYTES - offset;
    size_t remaining = bytes - progress->completed;
    int rc = ag_export_page(endpoint, context, range, &image);

    if (rc) {
      return rc;
    }
    if (!object_bytes) {
      object_bytes = image.object_bytes;
      domain = image.domain;
      if (bytes > object_bytes - range.offset - offset) {
        return -ERANGE;
      }
    } else if (image.object_bytes != object_bytes || image.domain != domain) {
      return -EPROTO;
    }
    rc = ag_unpack_page(&image.block, scratch, sizeof(scratch));
    if (rc) {
      return rc;
    }
    if (count > remaining) {
      count = remaining;
    }
    memcpy(output + progress->completed, scratch + offset, count);
    progress->completed += count;
    progress->version = image.range.version;
    range.version = image.range.version;
    range.offset += DRM_AIGPU_PAGE_BYTES;
    offset = 0;
  }
  return 0;
}

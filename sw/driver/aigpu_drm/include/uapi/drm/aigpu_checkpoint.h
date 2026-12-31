/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_DRM_CHECKPOINT_H
#define AIGPU_DRM_CHECKPOINT_H

#include <uapi/drm/aigpu_tier.h>

#define DRM_AIGPU_CAP_PAGE_IMAGE (1ULL << 12)
#define DRM_AIGPU_IMAGE_LINES 64U
#define DRM_AIGPU_IMAGE_LINE_BYTES 64U
#define DRM_AIGPU_IMAGE_WORD_BYTES 4U

/*
 * Byte-exact encoding of a 4096-byte page. Process lines in order.
 * A literal bit contributes 64 bytes, a repeated bit contributes one
 * nonzero four-byte word, and an unset pair denotes a zero line.
 * The two masks are disjoint. A literal cannot encode a uniform word
 * pattern. Unused data bytes are zero.
 */
struct drm_aigpu_block {
  __aligned_u64 literal;
  __aligned_u64 repeated;
  __u32 bytes;
  __u32 reserved;
  __u8 data[DRM_AIGPU_PAGE_BYTES];
};

/*
 * Read one page without taking a fault or changing its placement,
 * transfer marks, stamp or accounting. Require an object-relative,
 * page-aligned range. A nonzero version compares the data version.
 * For fixed-domain allocations only page.domain is populated. The
 * returned block for an uncommitted managed page denotes all zeros.
 */
struct drm_aigpu_page_image {
  struct drm_aigpu_header header;
  __aligned_u64 context;
  struct drm_aigpu_range range;
  /* output */
  __aligned_u64 object_bytes;
  __aligned_u64 stamp;
  __u32 domain;
  __u32 access;
  struct drm_aigpu_page page;
  struct drm_aigpu_block block;
};

#define DRM_AIGPU_PAGE_IMAGE 0x1a
#define DRM_IOCTL_AIGPU_PAGE_IMAGE \
  DRM_IOWR(DRM_COMMAND_BASE + DRM_AIGPU_PAGE_IMAGE, struct drm_aigpu_page_image)

#endif

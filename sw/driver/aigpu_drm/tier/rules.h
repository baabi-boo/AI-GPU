/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_TIER_RULES_H
#define AIGPU_TIER_RULES_H

#include <uapi/drm/aigpu_tier.h>

static inline bool ag_tier_domain(__u8 domain) {
  return domain == DRM_AIGPU_DOMAIN_SYSTEM || domain == DRM_AIGPU_DOMAIN_LOCAL;
}

static inline bool ag_advice_valid(const struct drm_aigpu_advice *advice) {
  return !advice->reserved && !(advice->flags & ~DRM_AIGPU_RETAIN)
      && advice->priority <= DRM_AIGPU_PRIORITY_MAX
      && (!advice->preferred || ag_tier_domain(advice->preferred));
}

static inline bool ag_pressure_valid(const struct drm_aigpu_pressure *pressure) {
  return pressure->limit && pressure->limit <= DRM_AIGPU_TRIM_PAGES
      && pressure->minimum <= pressure->limit && !pressure->reserved
      && !(pressure->flags & ~(DRM_AIGPU_TRIM_DRY_RUN | DRM_AIGPU_TRIM_CLEAN))
      && pressure->priority <= DRM_AIGPU_PRIORITY_MAX
      && (!pressure->domain || ag_tier_domain(pressure->domain));
}

/* 64 lines with contributions of zero, four or 64 bytes each. */
static inline bool ag_encoding_size(__u32 bytes) {
  return bytes <= DRM_AIGPU_PAGE_BYTES && !(bytes & 3)
      && bytes / 64 + bytes % 64 / 4 <= 64;
}

static inline bool ag_receipt_valid(const struct drm_aigpu_page *page, __u64 stamp) {
  if (page->reserved || page->stamp > stamp || !ag_advice_valid(&page->advice)) {
    return false;
  }
  if (!page->domain) {
    return !page->marks && (page->saved == 1 ? ag_encoding_size(page->encoded)
                                             : !page->saved && !page->encoded && !page->stamp);
  }
  return !page->saved && !page->encoded && ag_tier_domain(page->domain)
      && (!page->marks || page->stamp) && page->marks != DRM_AIGPU_MARK_DIRTY
      && !(page->marks & ~(DRM_AIGPU_MARK_ACCESSED | DRM_AIGPU_MARK_DIRTY));
}

static inline bool ag_victim_allowed(const struct drm_aigpu_pressure *pressure,
                                     const struct drm_aigpu_page *page) {
  return page->domain && (!pressure->domain || pressure->domain == page->domain)
      && !(page->advice.flags & DRM_AIGPU_RETAIN) && page->advice.priority <= pressure->priority
      && (!pressure->oldest_through || page->stamp <= pressure->oldest_through)
      && (!(pressure->flags & DRM_AIGPU_TRIM_CLEAN) || !(page->marks & DRM_AIGPU_MARK_DIRTY));
}

/* This strict ordering is shared with the client checking a trim receipt. */
static inline bool ag_victim_before(const struct drm_aigpu_victim *left,
                                    const struct drm_aigpu_victim *right) {
  const struct drm_aigpu_page *a = &left->before;
  const struct drm_aigpu_page *b = &right->before;
  __u8 dirty_a = a->marks & DRM_AIGPU_MARK_DIRTY;
  __u8 dirty_b = b->marks & DRM_AIGPU_MARK_DIRTY;

  if (a->advice.priority != b->advice.priority) {
    return a->advice.priority < b->advice.priority;
  }
  if (a->stamp != b->stamp) {
    return a->stamp < b->stamp;
  }
  if (dirty_a != dirty_b) {
    return dirty_a < dirty_b;
  }
  if (left->range.object != right->range.object) {
    return left->range.object < right->range.object;
  }
  return left->range.offset < right->range.offset;
}

#endif

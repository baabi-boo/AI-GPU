/* SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0) */
#ifndef AIGPU_TIER_INTERNAL_H
#define AIGPU_TIER_INTERNAL_H

#include "../memory/memory.h"
#include "rules.h"

#define AG_SAVED_LIMIT (32ULL << 20)
#define AG_SAVED_DEVICE_LIMIT (64ULL << 20)
#define AG_ENCODED_LIMIT (8ULL << 20)
#define AG_ENCODED_DEVICE_LIMIT (32ULL << 20)

struct ag_saved {
  __u64 literal;
  __u64 repeated;
  __u32 bytes;
  __u8 data[];
};

struct ag_candidate {
  struct ag_page *page;
  struct ag_saved *snapshot;
};

struct ag_eviction {
  struct ag_candidate candidates[DRM_AIGPU_TIER_PAGES];
  __u64 encoded;
  __u32 count;
};

bool ag_snapshot_valid(const struct ag_saved *saved);
int ag_snapshot_encode(const __u8 *page, struct ag_saved **out);
int ag_snapshot_decode(const struct ag_saved *saved, __u8 *destination);
void ag_release_resident(struct ag_space *space, struct ag_page *page);
void ag_drop_saved(struct ag_space *space, struct ag_page *page, bool restored);
void ag_page_receipt(const struct ag_page *page, struct drm_aigpu_page *receipt);
int ag_stage_eviction(struct ag_space *space, struct ag_eviction *selection,
                      __u64 restored, __u64 reclaimed);
void ag_rollback_eviction(struct ag_eviction *selection);
void ag_commit_eviction(struct ag_space *space, struct ag_eviction *selection);
int ag_choose_victims(struct ag_space *space, const struct drm_aigpu_pressure *pressure,
                      struct drm_aigpu_victim *victims, struct ag_eviction *selection,
                      __u32 *eligible, struct ag_page *const *exclude, __u32 excluded);
bool ag_cache_valid(const struct ag_space *space);
int ag_cache_command(struct ag_file *file, struct drm_aigpu_cache *request);
int ag_tier_command(struct ag_file *file, struct drm_aigpu_tier *request);
int ag_trim_command(struct ag_file *file, struct drm_aigpu_trim *request);

#endif

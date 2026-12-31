// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_DRM_POLICY_H
#define AIGPU_B2_DRM_POLICY_H

#include <aigpu/drm_client.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuDrmHistory;
typedef aigpuHandle aigpuDrmSurvey;

enum {
  AIGPU_TYPE_DRM_HISTORY = 105,
  AIGPU_TYPE_DRM_SURVEY = 106
};

enum {
  AIGPU_DRM_ABSENT,
  AIGPU_DRM_SAVED,
  AIGPU_DRM_RESIDENT_SYSTEM,
  AIGPU_DRM_RESIDENT_LOCAL,
  AIGPU_DRM_LOCATIONS
};

typedef struct {
  uint64_t committed;
  uint64_t failed;
  uint64_t assigned_bytes;
  uint64_t evicted_bytes;
  uint64_t restored_bytes;
  uint64_t encoded_bytes;
  uint64_t reclaimed_bytes;
  uint64_t deviations;
  uint32_t peak_pages;
} aigpuDrmCacheStatistics;

typedef struct {
  uint64_t cursor;
  uint64_t lost;
  size_t count;
  uint32_t saturated;
} aigpuDrmHistoryInfo;

typedef struct {
  uint64_t sequence;
  uint64_t ticket;
  uint64_t object;
  uint64_t offset;
  uint64_t address;
  uint64_t transfer_bytes;
  uint64_t stored_bytes;
  uint64_t released_bytes;
  uint32_t access;
  uint32_t requests;
  uint32_t system;
  uint32_t local;
  uint32_t displaced;
  uint32_t restored;
  uint32_t deviations;
  int32_t status;
  uint32_t automatic;
} aigpuDrmServiceRecord;

typedef struct {
  uint64_t object;
  uint64_t offset;
  uint64_t version;
  size_t bytes;
  uint64_t stamp;
  uint32_t location;
  struct drm_aigpu_advice advice;
  uint32_t encoded;
  uint32_t accessed;
  uint32_t dirty;
} aigpuDrmPage;

typedef struct {
  uint64_t oldest_through;
  uint32_t priority;
  uint32_t clean_only;
} aigpuDrmReclaim;

typedef struct {
  uint64_t stamp;
  size_t pages;
  size_t logical_bytes;
  size_t local_bytes;
  size_t system_bytes;
  size_t saved_bytes;
  size_t encoded_bytes;
  size_t absent_bytes;
  size_t accessed_bytes;
  size_t dirty_bytes;
  size_t retained_bytes;
  size_t eligible_bytes;
} aigpuDrmPageTotals;

typedef struct {
  size_t added;
  size_t removed;
  size_t unchanged;
  size_t changed;
  size_t version_changed;
  size_t stamp_changed;
  size_t advice_changed;
  size_t marks_changed;
  size_t transitions[AIGPU_DRM_LOCATIONS][AIGPU_DRM_LOCATIONS];
} aigpuDrmPageChanges;

// Working-set policy belongs to the lease. NULL selects per-page
// preferences with fallback and no eviction. DRY_RUN cannot be stored.
aigpuResult aigpuDrmCacheEnable(aigpuDrmLease lease, const struct drm_aigpu_service_policy* policy);
aigpuResult aigpuDrmCachePolicy(aigpuDrmLease lease, struct drm_aigpu_service_policy* policy);
aigpuResult aigpuDrmCacheInfo(aigpuDrmLease lease, struct drm_aigpu_cache* info);
aigpuResult aigpuDrmCacheStats(aigpuDrmLease lease, aigpuDrmCacheStatistics* stats);
aigpuResult aigpuDrmCacheHistory(aigpuDrmLease lease, uint64_t after, aigpuDrmHistory* history);
aigpuResult aigpuDrmHistoryGet(aigpuDrmHistory history, aigpuDrmHistoryInfo* info);
aigpuResult aigpuDrmHistoryAt(aigpuDrmHistory history, size_t index, aigpuDrmServiceRecord* record);
aigpuResult aigpuDrmCacheService(aigpuDrmLease lease, const struct drm_aigpu_fault* receipt,
                                 uint32_t preview, struct drm_aigpu_service* service);
aigpuResult aigpuDrmCacheTrim(aigpuDrmLease lease, const struct drm_aigpu_pressure* pressure,
                              struct drm_aigpu_trim* trim);
aigpuResult aigpuDrmCacheAdvise(aigpuDrmLease lease, aigpuDrmRegion region,
                                const struct drm_aigpu_advice* advice, uint64_t guard);
aigpuResult aigpuDrmCacheEvict(aigpuDrmLease lease, aigpuDrmRegion region, uint64_t guard,
                               struct ag_tier_progress* progress);
aigpuResult aigpuDrmCacheFill(aigpuDrmLease lease, aigpuDrmRegion region,
                              const void* pattern, size_t width, uint64_t guard);

// Survey and history handles are immutable. An absent page index
// from Locate is SIZE_MAX. NULL reclaim permits all ages and priorities.
aigpuResult aigpuDrmSurveyCreate(aigpuDrmLease lease, size_t count, const aigpuDrmRegion* regions,
                                 aigpuDrmSurvey* survey);
aigpuResult aigpuDrmSurveyTotals(aigpuDrmSurvey survey, const aigpuDrmReclaim* reclaim,
                                 aigpuDrmPageTotals* totals);
aigpuResult aigpuDrmSurveyAt(aigpuDrmSurvey survey, size_t index, aigpuDrmPage* page);
aigpuResult aigpuDrmSurveyLocate(aigpuDrmSurvey survey, uint64_t object, uint64_t offset, size_t* index);
aigpuResult aigpuDrmSurveyCompare(aigpuDrmSurvey current, aigpuDrmSurvey previous,
                                  aigpuDrmPageChanges* changes);
// Pass NULL and zero capacity for a size query. Domain zero means either.
aigpuResult aigpuDrmSurveyCandidates(aigpuDrmSurvey survey, const aigpuDrmReclaim* reclaim,
                                     uint32_t domain, size_t* indices, size_t capacity, size_t* count);

#ifdef __cplusplus
}
#endif
#endif

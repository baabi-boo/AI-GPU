// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void configure(aigpuDrmLease lease) {
  struct drm_aigpu_service_policy policy;
  OK(aigpuDrmCacheEnable(lease, NULL));
  OK(aigpuDrmCachePolicy(lease, &policy));
  CHECK(policy.flags == DRM_AIGPU_SERVICE_FALLBACK && !policy.domain);
  policy.domain = MANAGED;
  INVALID(aigpuDrmCacheEnable(lease, &policy));
  policy.domain = 0;
  policy.flags = DRM_AIGPU_SERVICE_DRY_RUN;
  INVALID(aigpuDrmCacheEnable(lease, &policy));
  policy.flags = DRM_AIGPU_SERVICE_CLEAN;
  INVALID(aigpuDrmCacheEnable(lease, &policy));
  policy.flags = DRM_AIGPU_SERVICE_EVICT;
  policy.priority = 3;
  policy.reserved = 1;
  INVALID(aigpuDrmCacheEnable(lease, &policy));
  policy.reserved = 0;
  OK(aigpuDrmCacheEnable(lease, &policy));
  struct drm_aigpu_service_policy actual;
  OK(aigpuDrmCachePolicy(lease, &actual));
  CHECK(!memcmp(&policy, &actual, sizeof(policy)));
}

static void service(void) {
  aigpuDrmLease lease = reserve_memory(AIGPU_DRM_FAULT_SYSTEM, PAGE, 2 * PAGE);
  configure(lease);
  aigpuDrmRegion view = mapped(lease, 4 * PAGE, MANAGED);
  aigpuDrmRegion first = slice(view, 0, PAGE);
  aigpuDrmRegion active = slice(view, 0, 3 * PAGE);
  aigpuDrmRegion last = slice(view, 3 * PAGE, PAGE);
  struct drm_aigpu_advice pinned = {.flags = DRM_AIGPU_RETAIN, .preferred = LOCAL, .priority = 4};
  struct drm_aigpu_advice invalid = pinned;
  invalid.preferred = MANAGED;
  INVALID(aigpuDrmCacheAdvise(lease, first, &invalid, 0));
  invalid = pinned;
  invalid.reserved = 1;
  INVALID(aigpuDrmCacheAdvise(lease, first, &invalid, 0));
  OK(aigpuDrmCacheAdvise(lease, first, &pinned, 0));
  OK(aigpuDrmLeaseSetPolicy(lease, AIGPU_DRM_FAULT_MANUAL));
  uint8_t byte = 0x72;
  BUSY(aigpuDrmRegionFill(active, &byte, 1, 0));
  struct drm_aigpu_fault fault;
  OK(aigpuDrmLeaseFault(lease, &fault));
  struct drm_aigpu_service action;
  INVALID(aigpuDrmCacheService(lease, &fault, 2, &action));
  OK(aigpuDrmCacheService(lease, &fault, 1, &action));
  CHECK(action.requests == 3 && action.assigned_system == 2 && action.assigned_local == 1);
  INVALID(aigpuDrmCacheService(lease, &fault, 0, NULL));
  OK(aigpuDrmCacheService(lease, &fault, 0, &action));
  BUSY(aigpuDrmCacheService(lease, &fault, 0, &action));
  fill(active, byte);

  aigpuDrmRegion ranges[] = {active, first, view};
  aigpuDrmSurvey before;
  OK(aigpuDrmSurveyCreate(lease, COUNT(ranges), ranges, &before));
  aigpuDrmPageTotals totals;
  OK(aigpuDrmSurveyTotals(before, NULL, &totals));
  CHECK(totals.pages == 4 && totals.logical_bytes == 4 * PAGE && totals.local_bytes == PAGE);
  CHECK(totals.eligible_bytes == 2 * PAGE && totals.retained_bytes == PAGE && totals.absent_bytes == PAGE);
  aigpuDrmPage page;
  OK(aigpuDrmSurveyAt(before, 0, &page));
  CHECK(page.location == AIGPU_DRM_RESIDENT_LOCAL && page.advice.flags == DRM_AIGPU_RETAIN);
  CHECK(page.bytes == PAGE && page.dirty);
  size_t index;
  OK(aigpuDrmSurveyLocate(before, page.object, 2 * PAGE + 10, &index));
  CHECK(index == 2);
  OK(aigpuDrmSurveyLocate(before, page.object, 4 * PAGE, &index));
  CHECK(index == SIZE_MAX);
  aigpuDrmReclaim select = {.priority = 8};
  INVALID(aigpuDrmSurveyTotals(before, &select, &totals));
  select.priority = 2;
  size_t count;
  OK(aigpuDrmSurveyCandidates(before, &select, SYSTEM, NULL, 0, &count));
  CHECK(count == 2);
  size_t indices[2] = {99, 99};
  RANGE(aigpuDrmSurveyCandidates(before, &select, SYSTEM, indices, 1, &count));
  CHECK(count == 2 && indices[0] == 99);
  OK(aigpuDrmSurveyCandidates(before, &select, 0, indices, 2, &count));
  CHECK(indices[0] == 1 && indices[1] == 2);
  select.clean_only = 1;
  OK(aigpuDrmSurveyCandidates(before, &select, 0, indices, 2, &count));
  CHECK(!count);

  OK(aigpuDrmLeaseSetPolicy(lease, AIGPU_DRM_FAULT_WORKING_SET));
  OK(aigpuDrmCacheFill(lease, last, &byte, 1, 0));
  expect_bytes(view, byte);
  aigpuDrmSurvey after;
  OK(aigpuDrmSurveyCreate(lease, 1, &view, &after));
  aigpuDrmPageChanges changes;
  OK(aigpuDrmSurveyCompare(after, before, &changes));
  CHECK(changes.transitions[AIGPU_DRM_RESIDENT_SYSTEM][AIGPU_DRM_SAVED] == 1);
  CHECK(changes.transitions[AIGPU_DRM_ABSENT][AIGPU_DRM_RESIDENT_SYSTEM] == 1);
  CHECK(changes.version_changed == 4 && changes.changed == 4);
  struct drm_aigpu_cache info;
  OK(aigpuDrmCacheInfo(lease, &info));
  CHECK(info.saved_bytes == PAGE && info.encoded_bytes == 256);
  aigpuDrmCacheStatistics stats;
  OK(aigpuDrmCacheStats(lease, &stats));
  CHECK(stats.committed == 2 && stats.assigned_bytes == 4 * PAGE && stats.peak_pages == 3);
  aigpuDrmHistory history;
  OK(aigpuDrmCacheHistory(lease, 0, &history));
  aigpuDrmHistoryInfo log;
  OK(aigpuDrmHistoryGet(history, &log));
  CHECK(log.count == 2 && log.cursor == 2 && !log.lost);
  aigpuDrmServiceRecord record;
  OK(aigpuDrmHistoryAt(history, 0, &record));
  CHECK(record.requests == 3 && !record.automatic && record.ticket == fault.ticket);
  OK(aigpuDrmHistoryAt(history, 1, &record));
  CHECK(record.displaced == 1 && record.automatic && record.stored_bytes == 256);
  RANGE(aigpuDrmHistoryAt(history, 2, &record));
  struct drm_aigpu_pressure pressure = {
    .limit = 1, .flags = DRM_AIGPU_TRIM_DRY_RUN, .priority = 7, .domain = SYSTEM
  };
  struct drm_aigpu_trim trim;
  OK(aigpuDrmCacheTrim(lease, &pressure, &trim));
  CHECK(trim.count == 1 && trim.eligible == 2);
  pressure.flags = 0;
  OK(aigpuDrmCacheTrim(lease, &pressure, &trim));
  CHECK(trim.count == 1 && trim.eligible == 2);
  struct ag_tier_progress progress;
  OK(aigpuDrmCacheEvict(lease, last, 0, &progress));
  CHECK(progress.evicted_bytes == PAGE && progress.encoded_bytes == 256);

  DROP(first);
  DROP(last);
  DROP(active);
  DROP(view);
  DROP(lease);
  OK(aigpuDrmSurveyTotals(after, NULL, &totals));
  CHECK(totals.saved_bytes == PAGE);
  DROP(after);
  DROP(before);
  DROP(history);
}

int main(void) {
  service();
  puts("runtime_b2 DRM C page pressure, manual/automatic service and immutable surveys: PASS");
  return 0;
}

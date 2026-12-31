// SPDX-License-Identifier: Apache-2.0
#include "policy.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Code;

namespace {

Reclaim select_pages(const aigpuDrmReclaim* reclaim) {
  if (!reclaim) {
    return {};
  }
  require(reclaim->priority <= DRM_AIGPU_PRIORITY_MAX, Code::invalid_argument, "page priority too high");
  return {static_cast<uint8_t>(reclaim->priority), reclaim->oldest_through, flag(reclaim->clean_only)};
}

} // namespace

aigpuResult aigpuDrmSurveyCreate(aigpuDrmLease lease, size_t count, const aigpuDrmRegion* regions,
                                aigpuDrmSurvey* survey) {
  return driver::object<PageSurvey>(survey, [&] {
    return driver::cache(lease).survey(objects<Region>(count, regions, 65536));
  });
}

aigpuResult aigpuDrmSurveyTotals(aigpuDrmSurvey survey, const aigpuDrmReclaim* reclaim,
                                aigpuDrmPageTotals* totals) {
  return driver::query(totals, [&] {
    auto snapshot = get<PageSurvey>(survey);
    auto t = snapshot->totals(select_pages(reclaim));
    return aigpuDrmPageTotals{snapshot->stamp(), t.pages, t.logical_bytes, t.local_bytes,
                              t.system_bytes, t.saved_bytes, t.encoded_bytes, t.absent_bytes,
                              t.accessed_bytes, t.dirty_bytes, t.retained_bytes, t.eligible_bytes};
  });
}

aigpuResult aigpuDrmSurveyAt(aigpuDrmSurvey survey, size_t index, aigpuDrmPage* page) {
  return driver::query(page, [&] {
    auto p = get<PageSurvey>(survey)->page(index);
    return aigpuDrmPage{p.object, p.offset, p.version, p.bytes, p.stamp,
                        static_cast<uint32_t>(p.location), impl::encode(p.advice),
                        p.encoded, p.accessed, p.dirty};
  });
}

aigpuResult aigpuDrmSurveyLocate(aigpuDrmSurvey survey, uint64_t object, uint64_t offset,
                                size_t* index) {
  return driver::query(index, [&] {
    return get<PageSurvey>(survey)->locate(object, offset).value_or(SIZE_MAX);
  });
}

aigpuResult aigpuDrmSurveyCompare(aigpuDrmSurvey current, aigpuDrmSurvey previous,
                                 aigpuDrmPageChanges* changes) {
  return driver::query(changes, [&] {
    auto diff = get<PageSurvey>(current)->since(*get<PageSurvey>(previous));
    aigpuDrmPageChanges result{};
    result.added = diff.added;
    result.removed = diff.removed;
    result.unchanged = diff.unchanged;
    result.changed = diff.changed;
    result.version_changed = diff.version_changed;
    result.stamp_changed = diff.stamp_changed;
    result.advice_changed = diff.advice_changed;
    result.marks_changed = diff.marks_changed;
    static_assert(AIGPU_DRM_LOCATIONS == std::tuple_size_v<decltype(diff.transitions)>);
    for (size_t i = 0; i < diff.transitions.size(); ++i) {
      const auto& row = diff.transitions[i];
      std::copy(row.begin(), row.end(), result.transitions[i]);
    }
    return result;
  });
}

aigpuResult aigpuDrmSurveyCandidates(aigpuDrmSurvey survey, const aigpuDrmReclaim* reclaim,
                                    uint32_t domain, size_t* indices, size_t capacity, size_t* count) {
  return driver::call([&] {
    auto& length = output(count);
    check_array(indices, capacity, SIZE_MAX);
    auto candidates = get<PageSurvey>(survey)->candidates(select_pages(reclaim),
                                                           driver::preference(domain));
    length = candidates.size();
    if (indices) {
      require(capacity >= length, Code::out_of_range, "short candidate list");
      std::copy(candidates.begin(), candidates.end(), indices);
    }
  });
}

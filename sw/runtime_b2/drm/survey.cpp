// SPDX-License-Identifier: Apache-2.0
#include "cache.hpp"

#include <tuple>

namespace aigpu::b2::drm {
namespace impl {

Location location(const drm_aigpu_page& page) {
  if (page.domain == DRM_AIGPU_DOMAIN_SYSTEM) {
    return Location::system;
  }
  if (page.domain == DRM_AIGPU_DOMAIN_LOCAL) {
    return Location::local;
  }
  return page.saved ? Location::saved : Location::absent;
}

Advice decode(drm_aigpu_advice advice) {
  Advice out;
  out.priority = advice.priority;
  out.retain = advice.flags & DRM_AIGPU_RETAIN;
  if (advice.preferred) {
    out.preferred = advice.preferred == DRM_AIGPU_DOMAIN_LOCAL ? Domain::local : Domain::system;
  }
  return out;
}

} // namespace impl
namespace {

using impl::check;
using impl::require;
constexpr std::size_t page_size = DRM_AIGPU_PAGE_BYTES;

struct Interval {
  const impl::Object* object;
  std::size_t begin;
  std::size_t end;
};

std::vector<Interval> ranges(const PageCache& cache, const std::vector<Region>& regions) {
  std::vector<Interval> result;
  result.reserve(regions.size());
  for (const auto& region : regions) {
    impl::CacheAccess::checked(cache, region);
    const auto* object = impl::Access::object(region).get();
    result.push_back({object, region.offset(), region.offset() + impl::page_extent(region)});
  }
  std::sort(result.begin(), result.end(), [](const Interval& a, const Interval& b) {
    return std::tie(a.object->handle, a.begin) < std::tie(b.object->handle, b.begin);
  });
  std::size_t count = 0;
  for (const auto range : result) {
    if (count) {
      auto& last = result[count - 1];
      if (last.object == range.object && range.begin <= last.end) {
        last.end = std::max(last.end, range.end);
        continue;
      }
    }
    result[count++] = range;
  }
  result.resize(count);
  return result;
}

using impl::decode;
using impl::location;

void inspect(impl::SurveyState& state, const impl::LeaseState& lease, Interval range) {
  auto count = (range.end - range.begin) / page_size;
  std::vector<drm_aigpu_page> pages(count);
  const auto& object = *range.object;
  drm_aigpu_range selection{object.handle, range.begin, 0};
  ag_tier_progress progress{};
  int status = ag_tier_pages(lease.api(), lease.id(), selection, count, pages.data(), &progress);
  check(status, "inspect DRM managed pages", {progress.range.completed, progress.range.version});
  std::size_t offset = range.begin;
  for (const auto& page : pages) {
    if (page.stamp > state.stamp) {
      throw DriverError(-EPROTO, "verify DRM page survey stamp");
    }
    bool accessed = page.marks & DRM_AIGPU_MARK_ACCESSED;
    bool dirty = page.marks & DRM_AIGPU_MARK_DIRTY;
    auto bytes = std::min(page_size, object.logical - offset);
    state.pages.push_back({object.handle, offset, progress.range.version, bytes, page.stamp,
                           location(page), decode(page.advice), page.encoded, accessed, dirty});
    offset += page_size;
  }
}

bool before(const PageRecord& a, const PageRecord& b) {
  return std::tie(a.advice.priority, a.stamp, a.dirty, a.object, a.offset)
       < std::tie(b.advice.priority, b.stamp, b.dirty, b.object, b.offset);
}

bool earlier(const PageRecord& a, const PageRecord& b) {
  return std::tie(a.object, a.offset) < std::tie(b.object, b.offset);
}

std::size_t index(Location where) {
  auto i = static_cast<std::size_t>(where);
  require(i < 4, Code::invalid_argument, "unknown managed page location");
  return i;
}

void compare(PageChanges& delta, const PageRecord& before, const PageRecord& after) {
  bool marks = before.accessed != after.accessed || before.dirty != after.dirty;
  bool advice = before.advice.priority != after.advice.priority
             || before.advice.preferred != after.advice.preferred
             || before.advice.retain != after.advice.retain;
  bool version = before.version != after.version;
  bool stamp = before.stamp != after.stamp;
  delta.marks_changed += marks;
  delta.advice_changed += advice;
  delta.version_changed += version;
  delta.stamp_changed += stamp;
  ++delta.transitions[index(before.location)][index(after.location)];
  if (marks || advice || version || stamp || before.location != after.location
      || before.encoded != after.encoded) {
    ++delta.changed;
  } else {
    ++delta.unchanged;
  }
}

} // namespace

bool PageRecord::resident() const noexcept {
  return location == Location::system || location == Location::local;
}

bool PageRecord::eligible(Reclaim policy) const {
  impl::validate_reclaim(policy);
  return resident() && !advice.retain && advice.priority <= policy.priority
      && (!policy.oldest_through || stamp <= policy.oldest_through) && (!policy.clean_only || !dirty);
}

std::size_t PageChanges::moves(Location from, Location to) const {
  return transitions[index(from)][index(to)];
}

PageSurvey PageCache::survey(const std::vector<Region>& regions) const {
  const auto& lease = impl::CacheAccess::state(*this);
  auto selection = ranges(*this, regions);
  auto state = std::make_shared<impl::SurveyState>();
  state->owner = lease;
  impl::Lock lock(lease->mutex);
  state->stamp = impl::accounting(*lease).stamp;
  for (const auto& range : selection) {
    inspect(*state, *lease, range);
  }
  return PageSurvey(std::move(state));
}

PageSurvey::PageSurvey(std::shared_ptr<const impl::SurveyState> state)
  : state_(std::move(state)) {
}

std::uint64_t PageSurvey::stamp() const {
  return impl::valid(state_, "empty DRM survey")->stamp;
}

std::size_t PageSurvey::size() const {
  return impl::valid(state_, "empty DRM survey")->pages.size();
}

PageRecord PageSurvey::page(std::size_t i) const {
  require(i < size(), Code::out_of_range, "DRM page survey index out of range");
  return state_->pages[i];
}

std::optional<std::size_t> PageSurvey::locate(std::uint64_t object, std::uint64_t offset) const {
  const auto& pages = impl::valid(state_, "empty DRM survey")->pages;
  auto target = std::make_pair(object, offset - offset % page_size);
  auto it = std::lower_bound(pages.begin(), pages.end(), target,
                             [](const PageRecord& entry, const auto& point) {
    return std::make_pair(entry.object, entry.offset) < point;
  });
  if (it == pages.end() || it->object != object || it->offset != target.second
      || offset - it->offset >= it->bytes) {
    return {};
  }
  return static_cast<std::size_t>(it - pages.begin());
}

PageTotals PageSurvey::totals(Reclaim policy) const {
  impl::validate_reclaim(policy);
  const auto& pages = impl::valid(state_, "empty DRM survey")->pages;
  PageTotals result;
  result.pages = pages.size();
  for (const auto& page : pages) {
    result.logical_bytes += page.bytes;
    result.encoded_bytes += page.encoded;
    switch (page.location) {
    case Location::local:
      result.local_bytes += page_size;
      break;
    case Location::system:
      result.system_bytes += page_size;
      break;
    case Location::saved:
      result.saved_bytes += page_size;
      break;
    case Location::absent:
      result.absent_bytes += page_size;
      break;
    }
    if (page.accessed) {
      result.accessed_bytes += page_size;
    }
    if (page.dirty) {
      result.dirty_bytes += page_size;
    }
    if (page.advice.retain && page.resident()) {
      result.retained_bytes += page_size;
    }
    if (page.eligible(policy)) {
      result.eligible_bytes += page_size;
    }
  }
  return result;
}

std::vector<std::size_t> PageSurvey::candidates(Reclaim policy, std::optional<Domain> domain) const {
  impl::validate_reclaim(policy);
  impl::preference(domain);
  const auto& pages = impl::valid(state_, "empty DRM survey")->pages;
  std::vector<std::size_t> result;
  for (std::size_t i = 0; i < pages.size(); ++i) {
    const auto& page = pages[i];
    if (!page.eligible(policy)) {
      continue;
    }
    if (!domain || (*domain == Domain::local) == (page.location == Location::local)) {
      result.push_back(i);
    }
  }
  std::sort(result.begin(), result.end(), [&pages](auto i, auto j) {
    return before(pages[i], pages[j]);
  });
  return result;
}

PageChanges PageSurvey::since(const PageSurvey& previous) const {
  const auto& now = *impl::valid(state_, "empty DRM survey");
  const auto& old = *impl::valid(previous.state_, "empty DRM survey");
  require(!now.owner.owner_before(old.owner) && !old.owner.owner_before(now.owner),
          Code::wrong_context, "DRM page surveys belong to different leases");
  require(now.stamp >= old.stamp, Code::invalid_argument, "DRM page survey clock moved backwards");
  PageChanges delta;
  auto a = old.pages.begin();
  auto b = now.pages.begin();
  while (a != old.pages.end() && b != now.pages.end()) {
    if (earlier(*a, *b)) {
      ++delta.removed;
      ++a;
    } else if (earlier(*b, *a)) {
      ++delta.added;
      ++b;
    } else {
      compare(delta, *a, *b);
      ++a;
      ++b;
    }
  }
  delta.removed += old.pages.end() - a;
  delta.added += now.pages.end() - b;
  return delta;
}

} // namespace aigpu::b2::drm

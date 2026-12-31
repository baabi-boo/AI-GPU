// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_program.hpp>
#include <aigpu/service.h>

#include <array>

namespace aigpu::b2::drm {

namespace impl {
struct SurveyState;
struct CacheAccess;
}

struct Advice {
  std::uint8_t priority = 0;
  std::optional<Domain> preferred;
  bool retain = false;
};

/// Only resident, non-retained pages at or below these thresholds
/// qualify. A zero stamp accepts all ages.
struct Reclaim {
  std::uint8_t priority = DRM_AIGPU_PRIORITY_MAX;
  std::uint64_t oldest_through = 0;
  bool clean_only = false;
};

/// Absent domain selects the page's advice, defaulting to SYSTEM.
/// Absent eviction excludes all victims. An explicit Reclaim permits
/// displacement while preserving the entire pending working set.
struct WorkingSet {
  std::optional<Domain> domain;
  std::optional<Reclaim> eviction;
  bool fallback = true;
};

struct Pressure {
  std::uint32_t limit = DRM_AIGPU_TRIM_PAGES;
  std::uint32_t minimum = 0;
  std::optional<Domain> domain;
  Reclaim select;
};

struct CacheStatistics {
  std::uint64_t committed = 0;
  std::uint64_t failed = 0;
  std::uint64_t assigned_bytes = 0;
  std::uint64_t evicted_bytes = 0;
  std::uint64_t restored_bytes = 0;
  std::uint64_t encoded_bytes = 0;
  std::uint64_t reclaimed_bytes = 0;
  std::uint64_t deviations = 0;
  std::uint32_t peak_pages = 0;
};

/// One attempted SERVICE commit. Failure captures the fault and
/// errno, leaving the placement and accounting fields at zero.
struct ServiceRecord {
  std::uint64_t sequence = 0;
  std::uint64_t ticket = 0;
  std::uint64_t object = 0;
  std::uint64_t offset = 0;
  std::uint64_t address = 0;
  std::uint64_t transfer_bytes = 0;
  std::uint64_t stored_bytes = 0;
  std::uint64_t released_bytes = 0;
  std::uint32_t access = 0;
  std::uint32_t requests = 0;
  std::uint32_t system = 0;
  std::uint32_t local = 0;
  std::uint32_t displaced = 0;
  std::uint32_t restored = 0;
  std::uint32_t deviations = 0;
  int status = 0;
  bool automatic = false;
};

struct ServiceHistory {
  static constexpr std::size_t capacity = 128;
  std::uint64_t cursor = 0;
  std::uint64_t lost = 0;
  bool saturated = false;
  std::vector<ServiceRecord> records;
};

enum class Location : std::uint8_t { absent, saved, system, local };

/// Object offsets and versions describe physical storage, including
/// when several virtual views contributed to the same observation.
struct PageRecord {
  std::uint64_t object;
  std::uint64_t offset;
  std::uint64_t version;
  std::size_t bytes;
  std::uint64_t stamp;
  Location location;
  Advice advice;
  std::uint32_t encoded;
  bool accessed;
  bool dirty;

  bool resident() const noexcept;
  bool eligible(Reclaim policy = {}) const;
};

struct PageTotals {
  std::size_t pages = 0;
  std::size_t logical_bytes = 0;
  std::size_t local_bytes = 0;
  std::size_t system_bytes = 0;
  std::size_t saved_bytes = 0;
  std::size_t encoded_bytes = 0;
  std::size_t absent_bytes = 0;
  std::size_t accessed_bytes = 0;
  std::size_t dirty_bytes = 0;
  std::size_t retained_bytes = 0;
  std::size_t eligible_bytes = 0;
};

/// Changes for the intersection of two sorted page sets. All counts
/// are pages, including a data-version change on their shared object.
struct PageChanges {
  std::size_t added = 0;
  std::size_t removed = 0;
  std::size_t unchanged = 0;
  std::size_t changed = 0;
  std::size_t version_changed = 0;
  std::size_t stamp_changed = 0;
  std::size_t advice_changed = 0;
  std::size_t marks_changed = 0;
  std::array<std::array<std::size_t, 4>, 4> transitions{};

  std::size_t moves(Location from, Location to) const;
};

/// A coherent observation through one exclusive lease wrapper. The
/// snapshot owns no storage mappings or device objects.
class PageSurvey final {
public:
  std::uint64_t stamp() const;
  std::size_t size() const;
  PageRecord page(std::size_t index) const;
  std::optional<std::size_t> locate(std::uint64_t object, std::uint64_t offset) const;
  PageTotals totals(Reclaim policy = {}) const;
  PageChanges since(const PageSurvey& previous) const;
  /// Page indices in the same order used to select TRIM victims.
  std::vector<std::size_t> candidates(Reclaim policy = {}, std::optional<Domain> domain = {}) const;

private:
  friend class PageCache;
  explicit PageSurvey(std::shared_ptr<const impl::SurveyState> state);
  std::shared_ptr<const impl::SurveyState> state_;
};

/// Cache metadata belongs to the original lease. Every handle shares
/// its policy, history, mutex, queue lanes and scheduler ordering domain.
class PageCache final {
public:
  explicit PageCache(Lease lease);

  /// Configures the selection rules and sets the lease to working_set.
  /// A subsequent Lease::set_policy can suspend or resume this mode.
  void enable(WorkingSet policy = {}) const;
  WorkingSet policy() const;
  drm_aigpu_cache info() const;
  CacheStatistics statistics() const;
  ServiceHistory history(std::uint64_t after = 0) const;

  /// Service exactly the observed ticket. Preview computes the same
  /// placement and compression costs without consuming it.
  drm_aigpu_service preview(const drm_aigpu_fault& fault) const;
  drm_aigpu_service service(const drm_aigpu_fault& fault) const;
  drm_aigpu_trim preview(Pressure pressure) const;
  drm_aigpu_trim trim(Pressure pressure) const;

  /// Survey the union of the page-aligned ranges. Repeated and
  /// overlapping regions are coalesced by object and page offset.
  PageSurvey survey(const std::vector<Region>& regions) const;
  void advise(const Region& region, Advice advice, std::uint64_t expected = 0) const;
  ag_tier_progress evict(const Region& region, std::uint64_t expected = 0) const;

  /// Fill through independent page-bounded commits. This retains the
  /// pattern phase across unaligned page boundaries. A DriverError
  /// includes the confirmed prefix for partial or interrupted writes.
  void fill(const Region& destination, const void* pattern, std::size_t width,
            std::uint64_t expected = 0) const;

private:
  friend struct impl::CacheAccess;
  explicit PageCache(std::shared_ptr<impl::LeaseState> lease);
  std::shared_ptr<impl::LeaseState> lease_;
};

/// Commands use the same ordering domain as the supplied bridge.
/// Data guards and current page placement are checked at dispatch.
class CacheBridge final {
public:
  explicit CacheBridge(Bridge bridge);

  Command advise(Region region, Advice advice, std::uint64_t expected = 0) const;
  Command evict(Region region, std::uint64_t expected = 0) const;
  Command trim(Pressure pressure) const;
  Command fill(Region destination, const void* pattern, std::size_t width,
               std::uint64_t expected = 0) const;

private:
  Bridge bridge_;
};

} // namespace aigpu::b2::drm

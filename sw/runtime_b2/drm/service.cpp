// SPDX-License-Identifier: Apache-2.0
#include "cache.hpp"

namespace aigpu::b2::drm {
namespace impl {

static void summarize(LeaseState& state, const drm_aigpu_service& receipt, ServiceRecord& record) {
  record.transfer_bytes = receipt.transfer_bytes;
  record.stored_bytes = receipt.encoded_bytes;
  record.released_bytes = receipt.reclaimed_bytes;
  record.system = receipt.assigned_system;
  record.local = receipt.assigned_local;
  record.displaced = receipt.displaced;
  record.restored = receipt.restored_bytes / DRM_AIGPU_PAGE_BYTES;
  record.deviations = receipt.deviations;
  record.requests = receipt.requests;
  accumulate(state.stats.resolved_system, record.system);
  accumulate(state.stats.resolved_local, record.local);
  accumulate(state.stats.fallbacks, record.deviations);
  auto& totals = state.service_stats;
  accumulate(totals.committed);
  accumulate(totals.assigned_bytes, (record.system + record.local) * DRM_AIGPU_PAGE_BYTES);
  accumulate(totals.evicted_bytes, receipt.evicted_bytes);
  accumulate(totals.restored_bytes, receipt.restored_bytes);
  accumulate(totals.encoded_bytes, record.stored_bytes);
  accumulate(totals.reclaimed_bytes, record.released_bytes);
  accumulate(totals.deviations, record.deviations);
  totals.peak_pages = std::max(totals.peak_pages, record.requests);
}

// Preallocated records ensure that logging cannot throw after a
// successful driver commit. Saturation preserves the last valid cursor.
int commit_service(LeaseState& state, const drm_aigpu_fault& fault, bool automatic,
                   drm_aigpu_service& receipt) {
  auto policy = encode(state.working_set, false);
  ServiceRecord record;
  record.status = ag_service(state.api(), &fault, policy, &receipt);
  record.automatic = automatic;
  record.ticket = fault.ticket;
  record.object = fault.object;
  record.offset = fault.page_offset;
  record.address = fault.address;
  record.access = fault.access;
  if (!record.status) {
    summarize(state, receipt, record);
  } else {
    accumulate(state.service_stats.failed);
  }
  if (state.service_sequence == UINT64_MAX) {
    state.journal_saturated = true;
  } else {
    record.sequence = ++state.service_sequence;
    state.journal[(record.sequence - 1) % state.journal.size()] = record;
  }
  return record.status;
}

} // namespace impl

using impl::CacheAccess;
using impl::Lock;
using impl::check;

drm_aigpu_service PageCache::preview(const drm_aigpu_fault& fault) const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  impl::validate_ticket(state, fault);
  auto policy = impl::encode(state.working_set, true);
  drm_aigpu_service receipt{};
  check(ag_service(state.api(), &fault, policy, &receipt), "preview DRM working set");
  return receipt;
}

drm_aigpu_service PageCache::service(const drm_aigpu_fault& fault) const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  impl::validate_ticket(state, fault);
  drm_aigpu_service receipt{};
  check(impl::commit_service(state, fault, false, receipt), "commit DRM working set");
  return receipt;
}

CacheStatistics PageCache::statistics() const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  return state.service_stats;
}

ServiceHistory PageCache::history(std::uint64_t after) const {
  auto& state = *CacheAccess::state(*this);
  Lock lock(state.mutex);
  ServiceHistory result;
  result.cursor = state.service_sequence;
  result.saturated = state.journal_saturated;
  impl::require(after <= result.cursor, Code::out_of_range, "DRM service cursor is in the future");
  auto pending = result.cursor - after;
  if (pending > state.journal.size()) {
    result.lost = pending - state.journal.size();
    after += result.lost;
  }
  result.records.reserve(result.cursor - after);
  while (after < result.cursor) {
    result.records.push_back(state.journal[after % state.journal.size()]);
    ++after;
  }
  return result;
}

} // namespace aigpu::b2::drm

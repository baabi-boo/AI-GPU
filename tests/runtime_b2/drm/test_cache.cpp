// SPDX-License-Identifier: Apache-2.0
// The driver's tier client must resolve its own memory declarations
// even when the runtime C headers precede the driver include directory.
#include <aigpu/tier.h>
#include <aigpu/memory.h>
#include <aigpu/drm_cache.hpp>

#include "fixture.hpp"

using namespace test;

namespace {

static_assert(sizeof(ag_tier_progress::range) == sizeof(ag_progress));
static_assert(sizeof(aigpuManagedBuffer) == sizeof(aigpuHandle));

void rules() {
  auto lease = reserve();
  auto value = lease.allocate(4 * page + 39, Domain::managed);
  auto ordinary = lease.allocate(page, Domain::system);
  PageCache cache(lease);
  WorkingSet configured{Domain::local, Reclaim{4, 17, true}, false};
  cache.enable(configured);
  VERIFY(lease.policy() == FaultPolicy::working_set);
  auto sibling = PageCache(lease);
  VERIFY(sibling.policy().domain == Domain::local && !sibling.policy().fallback);
  VERIFY(sibling.policy().eviction->priority == 4 && sibling.policy().eviction->clean_only);
  VERIFY(sibling.policy().eviction->oldest_through == 17);
  lease.set_policy(FaultPolicy::manual);
  REJECT(Code::invalid_argument, cache.enable({Domain::managed, {}, true}));
  REJECT(Code::invalid_argument, cache.enable({{}, Reclaim{8}, true}));
  VERIFY(lease.policy() == FaultPolicy::manual && cache.policy().domain == Domain::local);
  REJECT(Code::invalid_argument, cache.advise(value, {8, {}, false}));
  REJECT(Code::invalid_argument, cache.advise(value, {1, Domain::managed, false}));
  REJECT(Code::invalid_argument, cache.advise(value.slice(1, page), {}));
  REJECT(Code::invalid_argument, cache.evict(value.slice(0, 5)));
  REJECT(Code::invalid_argument, cache.survey({ordinary}));
  REJECT(Code::invalid_argument, cache.trim({0, 0, {}, {}}));
  REJECT(Code::invalid_argument, cache.preview(Pressure{1, 2, {}, {}}));
  REJECT(Code::invalid_argument, cache.trim({2, 0, Domain::managed, {}}));
  REJECT(Code::invalid_argument, cache.trim({2, 0, {}, Reclaim{9}}));
  REJECT(Code::out_of_range, cache.history(1));
  auto foreign = reserve().allocate(page, Domain::managed);
  REJECT(Code::wrong_context, cache.survey({value, foreign}));
  REJECT(Code::wrong_context, cache.advise(foreign, {}));
  REJECT(Code::wrong_context, cache.evict(foreign));
  REJECT(Code::invalid_handle, PageCache(Lease{}));
  DRIVER_ERROR(-ESTALE, cache.advise(value, {}, 2));
  DRIVER_ERROR(-ESTALE, cache.evict(value, 2));
  VERIFY(!cache.info().stamp && !cache.statistics().committed);
  VERIFY(cache.history().records.empty());
}

void explicit_service() {
  auto board = device();
  auto lease = board.open(7).reserve(request(1, page, 2 * page));
  auto value = lease.allocate(4 * page, Domain::managed).map();
  PageCache cache(lease);
  auto first = value.slice(0, 3 * page);
  auto last = value.slice(3 * page, page);
  cache.advise(value.slice(0, page), {2, Domain::local, false});
  cache.enable({{}, Reclaim{1}, false});
  lease.set_policy(FaultPolicy::manual);
  DRIVER_ERROR(-EAGAIN, fill(first, 11));
  auto pending = lease.fault().value();
  auto preview = cache.preview(pending);
  VERIFY(preview.requests == 3 && preview.assigned_system == 2 && preview.assigned_local == 1);
  VERIFY(lease.fault()->ticket == pending.ticket && !cache.history().cursor);
  auto bad = pending;
  ++bad.ticket;
  DRIVER_ERROR(-ESTALE, cache.preview(bad));
  bad = pending;
  ++bad.object;
  DRIVER_ERROR(-ESTALE, cache.service(bad));
  bad = pending;
  ++bad.context;
  REJECT(Code::wrong_context, cache.preview(bad));
  auto committed = cache.service(pending);
  VERIFY(committed.assigned_system == 2 && committed.assigned_local == 1);
  VERIFY(cache.info().resident_local == page && cache.info().resident_system == 2 * page);
  DRIVER_ERROR(-ESTALE, cache.service(pending));
  fill(first, 11);
  auto history = cache.history();
  VERIFY(history.cursor == 1 && !history.saturated && history.records.size() == 1);
  auto event = history.records.front();
  VERIFY(!event.status && !event.automatic && event.sequence == 1);
  VERIFY(event.ticket == pending.ticket && event.object == pending.object);
  VERIFY(!event.offset && event.address == value.address() && event.access == DRM_AIGPU_ACCESS_WRITE);
  VERIFY(event.requests == 3 && event.transfer_bytes == first.size());
  VERIFY(event.system == 2 && event.local == 1 && !event.displaced && !event.restored);
  VERIFY(lease.statistics().resolved_system == 2 && !lease.statistics().fallbacks);
  cache.advise(last, {0, Domain::local, false});
  lease.set_policy(FaultPolicy::working_set);
  DRIVER_ERROR(-EDQUOT, last.read());
  auto stats = cache.statistics();
  VERIFY(stats.failed == 1 && stats.committed == 1);
  pending = lease.fault().value();
  DRIVER_ERROR(-EDQUOT, cache.preview(pending));
  VERIFY(cache.history().cursor == 2);
  cache.enable({{}, Reclaim{1}, true});
  auto renewed = last.read();
  VERIFY(renewed == Bytes(page, 0) && !lease.fault());
  history = cache.history(1);
  VERIFY(history.records.size() == 2 && !history.lost);
  auto error = history.records[0];
  auto done = history.records[1];
  VERIFY(error.automatic && error.status == -EDQUOT && error.ticket == pending.ticket);
  VERIFY(!error.transfer_bytes && !error.requests && !error.system && !error.local);
  VERIFY(!done.status && done.automatic && done.ticket == error.ticket);
  VERIFY(done.displaced == 1 && done.deviations == 1 && done.stored_bytes == 256);
  VERIFY(cache.statistics().peak_pages == 3 && cache.statistics().assigned_bytes == 4 * page);
  VERIFY(lease.statistics().fallbacks == 1 && cache.info().saved_bytes == page);
  VERIFY(first.read() == Bytes(first.size(), 11));
  stats = cache.statistics();
  auto info = cache.info();
  VERIFY(stats.evicted_bytes == info.evicted_bytes && stats.restored_bytes == info.restored_bytes);
  VERIFY(stats.encoded_bytes == info.total_encoded && stats.reclaimed_bytes == stats.encoded_bytes
         - info.encoded_bytes);
  VERIFY(stats.reclaimed_bytes && stats.restored_bytes);
  board.audit();
}

void fragments() {
  auto lease = device().open(100).reserve(request(1, 0, page));
  PageCache cache(lease);
  cache.enable({Domain::system, Reclaim{}, false});
  auto allocation = lease.allocate(3 * page + 61, Domain::managed);
  auto alias = allocation.map();
  auto pattern = data(16);
  for (std::size_t width : {1, 2, 4, 8, 16}) {
    for (std::size_t phase = 0; phase < width; ++phase) {
      auto base = phase % 2 ? alias : allocation;
      auto start = page - 16 + phase;
      auto length = 2 * page + 32;
      auto target = base.slice(start, length);
      auto expected = data(base.size(), static_cast<std::uint32_t>(width + phase));
      write(base, expected);
      auto version = base.info().version;
      cache.fill(target, pattern.data(), width, version);
      for (std::size_t i = 0; i < length; ++i) {
        expected[start + i] = pattern[i % width];
      }
      VERIFY(base.read() == expected);
      VERIFY(target.read() == Bytes(expected.begin() + start, expected.begin() + start + length));
      auto overlay = data(length, 113 + phase);
      write(target, overlay);
      std::copy(overlay.begin(), overlay.end(), expected.begin() + start);
      VERIFY(base.read() == expected);
      DRIVER_ERROR(-ESTALE, cache.fill(target, pattern.data(), width, version));
    }
  }
  auto history = cache.history();
  VERIFY(history.cursor == cache.statistics().committed && !history.saturated);
  VERIFY(history.lost > 0 && history.lost + history.records.size() == history.cursor);
  VERIFY(history.records.size() == ServiceHistory::capacity);
  std::uint64_t cursor = history.lost;
  for (auto entry : history.records) {
    VERIFY(entry.sequence == ++cursor && entry.ticket == cursor);
    VERIFY(entry.automatic && !entry.status && entry.system == 1 && !entry.local);
    VERIFY(entry.requests == 1 && entry.displaced == 1);
  }
  VERIFY(cache.history(cursor).records.empty());
  auto recent = cache.history(cursor - 5);
  VERIFY(recent.records.size() == 5 && !recent.lost);
  VERIFY(recent.records.front().sequence == cursor - 4);
  REJECT(Code::invalid_argument, cache.fill(alias, nullptr, 1));
  REJECT(Code::invalid_argument, cache.fill(alias, pattern.data(), 3));
  REJECT(Code::invalid_argument, cache.fill(alias, pattern.data(), 2));
  alias.protect(Mode::read);
  DRIVER_ERROR(-EACCES, cache.fill(alias, pattern.data(), 1));
}

void partial() {
  auto lease = reserve();
  auto region = lease.allocate(2 * page, Domain::managed);
  PageCache cache(lease);
  region.slice(0, page).prefetch(Domain::system);
  auto pattern = data(8);
  auto view = region.slice(page - 5, page);
  auto progress = DRIVER_ERROR(-EAGAIN, cache.fill(view, pattern.data(), pattern.size(), 1));
  VERIFY(progress.completed == 5 && progress.guard == region.info().version);
  VERIFY(region.slice(page - 5, 5).read() == Bytes(pattern.begin(), pattern.begin() + 5));
  auto fault = lease.fault();
  VERIFY(fault && fault->page_offset == page && fault->access == DRM_AIGPU_ACCESS_WRITE);
  cache.service(*fault);
  VERIFY(region.slice(page, page).read() == Bytes(page, 0));
  cache.fill(view, pattern.data(), pattern.size(), progress.guard);
  auto got = view.read();
  for (std::size_t i = 0; i < got.size(); ++i) {
    VERIFY(got[i] == pattern[i % 8]);
  }
}

} // namespace

int main() {
  rules();
  explicit_service();
  fragments();
  partial();
  return pass("working-set faults, bounded history and pattern fragmentation");
}

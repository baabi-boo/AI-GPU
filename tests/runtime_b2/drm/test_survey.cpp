// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

#include <aigpu/drm_cache.hpp>

using namespace test;

namespace {

void union_and_delta() {
  auto board = device();
  auto lease = board.open(8).reserve(request(1, 3 * page, 127 * page));
  auto a = lease.allocate(134 * page - 73, Domain::managed);
  auto alias = a.map(Mode::read);
  auto b = lease.allocate(7, Domain::managed).map();
  PageCache cache(lease);
  auto empty = cache.survey({});
  auto old = cache.survey({alias, a.slice(0, 3 * page), alias.slice(2 * page, page)});
  VERIFY(old.size() == 134 && !old.stamp());
  VERIFY(old.totals().logical_bytes == a.size() && old.totals().absent_bytes == 134 * page);
  VERIFY(old.since(empty).added == old.size() && empty.since(old).removed == old.size());
  VERIFY(old.since(old).unchanged == old.size());
  VERIFY(!old.locate(b.info().handle, 0));
  const auto key = a.info().handle;
  VERIFY(!old.locate(key, a.size()) && !old.locate(key, UINT64_MAX));
  VERIFY(!old.locate(key + 1, 0));
  for (unsigned i = 0; i < old.size(); ++i) {
    auto record = old.page(i);
    auto logical = i == 133 ? page - 73 : page;
    VERIFY(record.object == key && record.location == Location::absent);
    VERIFY(record.bytes == logical && record.offset == i * page);
    VERIFY(old.locate(key, i * page) == i);
    VERIFY(old.locate(key, i * page + logical - 1) == i);
    VERIFY(!record.resident() && !record.eligible());
    VERIFY(!record.encoded && !record.dirty && !record.accessed && record.version == 1);
  }
  a.slice(page, 127 * page).prefetch(Domain::system);
  a.slice(128 * page, page).prefetch(Domain::local);
  a.slice(133 * page, page - 73).prefetch(Domain::local);
  b.prefetch(Domain::local);
  cache.advise(a.slice(2 * page, 126 * page), {2, Domain::system, false});
  cache.advise(a.slice(133 * page, page - 73), {0, Domain::local, true});
  fill(a.slice(2 * page, 16 * page), 1);
  alias.slice(page, 8).read();
  fill(b, 33);
  auto now = cache.survey({b, a.slice(page, 66 * page),
                           alias.slice(63 * page, alias.size() - 63 * page), b, b});
  auto change = now.since(old);
  VERIFY(now.size() == 134 && change.added == 1 && change.removed == 1);
  VERIFY(change.moves(Location::absent, Location::local) == 2);
  VERIFY(change.moves(Location::absent, Location::system) == 127);
  VERIFY(change.moves(Location::absent, Location::absent) == 4);
  VERIFY(change.advice_changed == 127 && change.stamp_changed == 17 && change.marks_changed == 17);
  VERIFY(change.version_changed == 133 && change.changed == 133 && !change.unchanged);
  VERIFY(now.locate(key, page) == 0 && !now.locate(key, page - 1));
  VERIFY(now.locate(b.info().handle, 6) == 133 && !now.locate(b.info().handle, 7));
  VERIFY(now.stamp() == 3 && old.stamp() == 0);
  auto tail = now.page(132);
  VERIFY(tail.advice.retain && tail.advice.preferred == Domain::local && !tail.eligible());
  auto totals = now.totals();
  VERIFY(totals.logical_bytes == a.size() - page + b.size());
  VERIFY(totals.system_bytes == 127 * page && totals.local_bytes == 3 * page);
  VERIFY(totals.dirty_bytes == 17 * page && totals.accessed_bytes == 18 * page);
  VERIFY(totals.eligible_bytes == 129 * page && totals.retained_bytes == page);
  VERIFY(now.totals({1, 0, false}).eligible_bytes == 3 * page);
  VERIFY(now.totals({7, 0, true}).eligible_bytes == 112 * page);
  VERIFY(now.totals({7, 1, false}).eligible_bytes == 127 * page);
  auto evicted = cache.evict(a.slice(0, 128 * page));
  VERIFY(evicted.range.completed == 128 * page && evicted.evicted_bytes == 127 * page);
  VERIFY(evicted.encoded_bytes == 16 * 256);
  auto saved = cache.survey({a, b});
  auto delta = saved.since(now);
  VERIFY(delta.unchanged == 7 && delta.added == 1 && !delta.removed);
  VERIFY(delta.moves(Location::system, Location::saved) == 127);
  VERIFY(delta.marks_changed == 17 && !delta.version_changed && !delta.stamp_changed);
  VERIFY(saved.totals().saved_bytes == evicted.evicted_bytes);
  VERIFY(saved.totals().encoded_bytes == evicted.encoded_bytes);
  VERIFY(saved.page(1).location == Location::saved && !saved.page(1).encoded);
  VERIFY(saved.page(2).location == Location::saved && saved.page(2).encoded == 256);
  VERIFY(saved.page(2).stamp == 1 && !saved.page(2).resident());
  a.slice(0, 126 * page).prefetch(Domain::system);
  auto restored = cache.survey({a, b}).since(saved);
  VERIFY(restored.moves(Location::saved, Location::system) == 125);
  VERIFY(restored.moves(Location::absent, Location::system) == 1);
  VERIFY(!restored.advice_changed && !restored.stamp_changed);
  REJECT(Code::out_of_range, saved.page(saved.size()));
  REJECT(Code::invalid_argument, saved.candidates({8}));
  REJECT(Code::invalid_argument, saved.candidates({}, Domain::managed));
  REJECT(Code::invalid_argument, delta.moves(Location(4), Location::absent));
  REJECT(Code::invalid_argument, old.since(now));
  REJECT(Code::wrong_context, saved.since(PageCache(reserve()).survey({})));
  board.audit();
}

void candidates() {
  auto lease = reserve();
  auto first = lease.allocate(37 * page, Domain::managed);
  auto second = lease.allocate(29 * page, Domain::managed);
  PageCache cache(lease);
  for (auto region : {first, second}) {
    for (std::size_t i = 0; i < region.size() / page; ++i) {
      auto span = region.slice(i * page, page);
      auto domain = i % 2 ? Domain::system : Domain::local;
      span.prefetch(domain);
      cache.advise(span, {static_cast<std::uint8_t>(i % 5), {}, i % 11 == 0});
      if (i % 3 == 0) {
        fill(span, i + 1);
      } else if (i % 4 == 0) {
        span.read();
      }
    }
  }
  auto snapshot = cache.survey({first, second});
  for (std::uint8_t priority = 0; priority < 6; ++priority) {
    std::array<std::optional<Domain>, 3> domains{{{}, Domain::system, Domain::local}};
    for (auto domain : domains) {
      for (bool clean : {true, false}) {
        for (unsigned cutoff : {0U, 7U, 23U}) {
          Reclaim rules{priority, cutoff, clean};
          auto list = snapshot.candidates(rules, domain);
          auto trial = cache.preview(Pressure{32, 0, domain, rules});
          VERIFY(trial.eligible == list.size());
          VERIFY(trial.count == std::min<std::size_t>(32, list.size()));
          for (std::size_t i = 0; i < trial.count; ++i) {
            auto entry = snapshot.page(list[i]);
            VERIFY(entry.eligible(rules));
            VERIFY(entry.object == trial.victims[i].range.object);
            VERIFY(entry.offset == trial.victims[i].range.offset);
            VERIFY(entry.version == trial.victims[i].range.version);
          }
        }
      }
    }
  }
  VERIFY(!cache.survey({first, second}).since(snapshot).changed);
  auto result = cache.trim({32, 32, {}, {}});
  auto after = cache.survey({first, second});
  auto delta = after.since(snapshot);
  VERIFY(result.count == 32 && delta.changed == 32 && delta.unchanged == snapshot.size() - 32);
  VERIFY(after.candidates().size() + 32 == snapshot.candidates().size());
  VERIFY(after.totals().saved_bytes == 32 * page);
  DRIVER_ERROR(-ENOSPC, cache.trim({32, 32, {}, {}}));
}

void detached() {
  auto board = device();
  auto file = board.open(112);
  auto snapshot = [&] {
    auto lease = file.reserve(request());
    PageCache cache(lease);
    auto source = lease.allocate(12, Domain::managed).map();
    source.prefetch(Domain::system);
    fill(source, 12);
    return cache.survey({source});
  };
  auto a = snapshot();
  auto b = snapshot();
  auto cleanup = file.cleanup();
  VERIFY(cleanup.leases == 2 && cleanup.objects == 2 && cleanup.mappings == 2 && !cleanup.errors);
  VERIFY(a.page(0).dirty && a.totals().logical_bytes == 12);
  VERIFY(a.since(a).unchanged == 1);
  REJECT(Code::wrong_context, b.since(a));
  board.audit();
}

} // namespace

int main() {
  union_and_delta();
  candidates();
  detached();
  return pass("managed page union, survey transitions and trim order");
}

// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

#include <aigpu/drm_page_move.hpp>

using namespace test;

namespace {

void replay() {
  auto board = device();
  auto lease = board.open(27).reserve(request(2, page, 2 * page));
  b2::Context context;
  auto stream = context.stream();
  Bridge bridge(stream, lease);
  CacheBridge control(bridge);
  PageCache cache(lease);
  cache.enable({{}, Reclaim{}, true});
  auto input = lease.allocate(19 * page, Domain::managed).map();
  auto output = lease.allocate(input.size(), Domain::managed).map();
  auto host = context.allocate(input.size());
  auto plan = PageMove::copy(output, input, {3}).batches(1, 4);
  b2::Graph graph;
  auto value = data(16);
  auto original = value;
  auto advice = graph.add(control.advise(input, {1, Domain::local, false}));
  auto fill = graph.add(control.fill(input, value.data(), value.size()), {advice});
  auto trimmed = graph.add(control.trim({1, 1, {}, {}}), {fill});
  auto work = plan.append(graph, bridge, {}, {trimmed});
  auto evict_input = graph.add(control.evict(input), {work.back()});
  auto download = graph.add(bridge.download(host, output), {evict_input});
  graph.add(control.evict(output), {download});
  value.clear();
  auto executable = graph.instantiate();
  auto stats = executable.info().stats;
  VERIFY(stats.nodes == plan.size() + 6 && stats.levels == stats.nodes);
  VERIFY(stats.read_bytes == 2 * input.size() && stats.written_bytes == 3 * input.size());
  Bytes expected(input.size());
  for (std::size_t i = 0; i < expected.size(); ++i) {
    expected[i] = original[i % original.size()];
  }
  for (unsigned trial = 0; trial < 4; ++trial) {
    auto run = executable.launch(stream);
    VERIFY(run.wait().ok());
    VERIFY(stream.download(host).get() == expected);
    VERIFY(run.ticket(fill).profile().bytes_written == input.size());
    VERIFY(!run.ticket(trimmed).profile().bytes_read);
    VERIFY(run.profile().nodes.size() == stats.nodes);
    auto survey = cache.survey({input, output});
    VERIFY(survey.totals().saved_bytes == 2 * input.size());
    VERIFY(!cache.info().resident_local && !cache.info().resident_system);
    VERIFY(cache.statistics().peak_pages <= 3 && !cache.statistics().failed);
    VERIFY(!lease.fault());
  }
  auto direct = plan.compile(bridge);
  VERIFY(direct.launch(stream).wait().ok());
  VERIFY(output.read() == expected);
  board.audit();
}

void rejection() {
  auto lease = reserve();
  auto other = reserve();
  auto region = lease.allocate(73, Domain::managed);
  auto outside = other.allocate(page, Domain::managed);
  b2::Context context;
  auto stream = context.stream();
  Bridge bridge(stream, lease);
  CacheBridge cache(bridge);
  auto foreign = Bridge(stream, other);
  auto plan = PageMove::fill64(region.map().slice(0, 64), 1).batches(0);
  REJECT(Code::wrong_context, plan.compile(foreign));
  REJECT(Code::invalid_argument, plan.compile(bridge, {0, 1, 2}));
  REJECT(Code::wrong_context, cache.evict(outside));
  REJECT(Code::wrong_context, cache.advise(outside, {}));
  REJECT(Code::invalid_argument, cache.trim({1, 2, {}, {}}));
  REJECT(Code::invalid_argument, cache.fill(region, nullptr, 1));
  REJECT(Code::invalid_argument, cache.advise(region, {0, Domain::managed, true}));
  auto read_only = region.map(Mode::read);
  std::uint8_t one = 1;
  auto denied = stream.submit(cache.fill(read_only, &one, 1));
  VERIFY(denied.wait().status == Code::access_denied);
  stream.reset();
  auto fault = stream.submit(cache.fill(region, &one, 1));
  VERIFY(fault.wait().status == Code::busy && lease.fault());
  PageCache control(lease);
  control.service(*lease.fault());
  stream.reset();
  auto stale = cache.evict(region, region.info().version);
  fill(region, 2);
  VERIFY(stream.submit(stale).wait().status == Code::busy);
  stream.reset();
  auto keep = cache.advise(region, {2, {}, true});
  auto release = cache.advise(region, {});
  b2::Graph graph;
  graph.add(keep);
  graph.add(release);
  REJECT(Code::invalid_argument, graph.instantiate());
  auto resolved = graph.instantiate({b2::HazardPolicy::infer});
  VERIFY(resolved.info().stats.inferred_edges == 1);
  VERIFY(stream.submit(keep).wait().ok());
  VERIFY(stream.submit(cache.trim({1, 1, {}, {}})).wait().status == Code::out_of_memory);
  stream.reset();
  VERIFY(resolved.launch(stream).wait().ok());
  VERIFY(stream.submit(cache.trim({1, 1, {}, {}})).wait().ok());
  VERIFY(control.info().saved_bytes == page);
}

void shared_history() {
  auto board = device();
  auto lease = board.open(27).reserve(request(1, page, 2 * page));
  PageCache control(lease);
  control.enable({{}, Reclaim{}, true});
  std::array<Region, 4> regions;
  std::vector<std::thread> workers;
  std::atomic<unsigned> done{0};
  for (std::size_t i = 0; i < regions.size(); ++i) {
    regions[i] = lease.allocate(11 * page, Domain::managed);
    workers.emplace_back([&, i] {
      auto region = regions[i];
      auto value = data(8, i + 4);
      for (int k = 0; k < 12; ++k) {
        control.fill(region, value.data(), value.size());
        auto input = region.read();
        for (std::size_t j = 0; j < input.size(); ++j) {
          if (input[j] != value[j % 8]) {
            std::abort();
          }
        }
      }
      ++done;
    });
  }
  std::uint64_t seen = 0;
  while (done.load() < regions.size()) {
    auto observed = control.history(seen);
    seen += observed.lost;
    for (const auto& entry : observed.records) {
      if (entry.sequence != ++seen || !entry.automatic || entry.status) {
        std::abort();
      }
    }
    if (seen != observed.cursor) {
      std::abort();
    }
    std::this_thread::yield();
  }
  for (auto& worker : workers) {
    worker.join();
  }
  VERIFY(control.history().cursor >= seen && control.history().cursor == control.statistics().committed);
  VERIFY(control.statistics().evicted_bytes == control.info().evicted_bytes);
  VERIFY(control.statistics().encoded_bytes == control.info().total_encoded);
  board.audit();
}

} // namespace

int main() {
  replay();
  rejection();
  shared_history();
  return pass("eviction-aware host graphs and shared lease history");
}

// SPDX-License-Identifier: Apache-2.0
#include "monitor/check.h"
#include "monitor/advisor.h"
#include "monitor/age.h"
#include "monitor/capture.h"
#include "monitor/shaper.h"
#include "monitor/watch.h"

namespace monitor_check {

namespace {

void topology() {
  for (uint32_t x = 1; x <= 4; ++x) {
    for (uint32_t y = 1; y <= 4; ++y) {
      Geometry grid(x, y);
      size_t count = link_count(grid);
      REQUIRE(count == 2 * ((x - 1) * y + x * (y - 1)));
      std::array<bool, max_links> covered{};
      for (uint32_t node = 0; node < grid.size(); ++node) {
        Location site(grid, node);
        for (size_t p = 0; p < directions; ++p) {
          auto port = static_cast<Direction>(p);
          auto next = site.step(port);
          if (!next || port == Direction::local) {
            check::rejects<std::out_of_range>([&] { link_number(grid, node, port); });
            continue;
          }
          auto index = link_number(grid, node, port);
          REQUIRE(index < count && !covered[index]);
          covered[index] = true;
          auto origin = link_source(grid, index);
          REQUIRE(origin.first == node && origin.second == port);
          auto other = link_source(grid, index ^ 1);
          REQUIRE(other.first == grid.index(*next));
          REQUIRE(other.second == opposite(port));
        }
      }
      for (size_t i = 0; i < count; ++i) {
        REQUIRE(covered[i]);
      }
      check::rejects<std::out_of_range>([&] { link_source(grid, count); });
    }
  }
}

void sensors() {
  ActivityMap signals{};
  Compass<Link> inputs;
  Grid<bool> busy{};
  busy[2][4] = true;
  auto& site = signals[1];
  site.sense(busy, inputs, {}, false);
  REQUIRE(!site.progress && !site.injected && !site.ejected);
  REQUIRE(site.active[4] && flatten(site.busy) == (1u << 14));
  inputs[4].emplace();
  inputs[4]->header.quality = Quality::high;
  site.sense(busy, inputs, {}, true);
  REQUIRE(site.injected && site.progress && site.starvation);
  REQUIRE(site.quality == Quality::high);
  site.sense(busy, {}, inputs[4], false);
  REQUIRE(!site.injected && site.ejected && site.progress);
  site.sense(busy, {}, {}, false);

  check::rejects([&] { MeshWatch invalid(geometry, 3, 8); });
  check::rejects([&] { MeshWatch invalid(geometry, 8, 8); });
  MeshWatch watch(geometry, 4, 8);
  Policy policy;
  policy.starvation = 0;
  for (unsigned i = 0; i < 10; ++i) {
    watch.advance(signals, policy);
    REQUIRE(watch.state().age[1] == i);
    REQUIRE(watch.state().escape[1] == (i >= 5));
    REQUIRE(watch.state().deadlock == (i >= 9));
  }
  REQUIRE(watch.state().trips == 1);
  REQUIRE(watch.state().first.node == 1);
  REQUIRE(watch.state().first.port == Direction::south);
  REQUIRE(watch.state().first.channel == Network::escape);
  REQUIRE(watch.state().escape[2]);
  site.progress = true;
  watch.advance(signals, policy);
  REQUIRE(!watch.state().age[1]);
  REQUIRE(watch.state().deadlock);
  watch.advance(signals, policy);
  REQUIRE(!watch.state().deadlock);
  REQUIRE(watch.state().peak == 9);
  watch.reset();
  REQUIRE(!watch.state().peak);

  NetworkTotals sample;
  sample.nodes[0].injected = 3;
  sample.nodes[0].router.injected = 999;
  sample.nodes[0].router.watchdog = 999;
  sample.nodes[1].router.stalls = 7;
  sample.nodes[1].stalls = 2;
  sample.links[0] = {true, 3, 2};
  sample.links[1] = {true, 4, 1};
  sample.trips = 3;
  sample.max_wait = 7;
  PerfMonitor monitor(geometry);
  monitor.advance(sample);
  monitor.advance(sample);
  auto& result = monitor.state();
  REQUIRE(result.aggregate.injected == 3 && result.aggregate.stalls == 9);
  REQUIRE(result.aggregate.watchdog == 3);
  REQUIRE(result.peak_wait == 7 && result.cycles_active == 2);
  REQUIRE(result.link_transfers == 7 && result.link_errors == 3);
  monitor.reset();
  REQUIRE(result.cycles_active == 0 && result.aggregate.stalls == 0);
  PerfMonitor singleton(Geometry(1, 1));
  singleton.advance(sample);
  REQUIRE(!singleton.state().link_transfers && !singleton.state().aggregate.stalls);
}

void oldest() {
  check::rejects([&] { AgeMatrix bad(1); });
  check::rejects([&] { AgeMatrix bad(33); });
  for (unsigned count = 2; count <= 32; ++count) {
    AgeMatrix matrix(count);
    AgeRequests inputs;
    inputs.active = UINT32_MAX >> (32 - count);
    for (unsigned i = 0; i < count * 80; ++i) {
      auto grant = matrix.advance(inputs, {0, 0, true}, true);
      REQUIRE(grant.index == i % count);
      REQUIRE(grant.grant == (1u << grant.index));
      REQUIRE(!matrix.wait(grant.index));
    }
    check::rejects<std::out_of_range>([&] { matrix.wait(count); });
    check::rejects<std::out_of_range>([&] { matrix.peak(count); });
    matrix.reset();
    inputs.weights[0] = 4;
    check::rejects<std::out_of_range>([&] { matrix.advance(inputs, {}, true); });
    inputs.weights[0] = 3;
    check::rejects<std::out_of_range>([&] { matrix.signals(inputs, {4096, 0, false}); });
    if (count < 32) {
      inputs.active |= 1u << count;
      check::rejects<std::out_of_range>([&] { matrix.advance(inputs, {}, true); });
    }
    REQUIRE(!matrix.counters().grants);
  }
}

void diversion() {
  Advisor advisor(geometry);
  Consultation demand;
  demand.destination = {1, 1};
  demand.valid = true;
  for (auto& port : demand.credits) {
    port.fill(8);
  }
  auto& hint = advisor.output();
  advisor.advance(demand, {});
  REQUIRE(hint.output == Direction::east);
  REQUIRE(hint.next == Direction::south);
  REQUIRE(hint.paths == 2 && hint.permitted == 6);
  demand.hot[1] = true;
  advisor.advance(demand, {});
  REQUIRE(hint.output == Direction::south && hint.diverted);
  REQUIRE(hint.next == Direction::east);
  demand.hot[1] = false;
  demand.credits[1][0] = 6;
  advisor.advance(demand, {});
  REQUIRE(hint.output == Direction::south && hint.diverted);
  advisor.reset();
  advisor.advance(demand, {});
  REQUIRE(hint.output == Direction::east && !hint.diverted);

  demand.deadlock = true;
  advisor.advance(demand, {});
  REQUIRE(hint.mode == Route::escape && hint.promote && hint.reason == Promotion::deadlock);
  demand.deadlock = false;
  demand.adaptive = false;
  demand.input = Direction::east;
  advisor.advance(demand, {});
  REQUIRE(!hint.legal && hint.reason == Promotion::blocked && hint.promote);
  demand.credits[4][4] = 32;
  check::rejects<std::out_of_range>([&] { advisor.advance(demand, {}); });
  REQUIRE(advisor.counters().decisions == 3);
}

void congested() {
  check::rejects([&] { Congestion invalid(geometry, 3); });
  check::rejects([&] { Congestion invalid(geometry, 33); });
  ActivityMap entries{};
  for (auto& item : entries) {
    item.injected = true;
    item.starvation = true;
    for (auto& inputs : item.busy) {
      inputs.fill(true);
    }
    item.active = by_network(item.busy);
  }
  Congestion meter(Geometry(4, 4), 32);
  for (int i = 1; i <= 36; ++i) {
    meter.advance(entries, false);
    auto& signal = meter.state();
    REQUIRE(signal.severity == Severity::critical);
    REQUIRE(signal.imbalance == std::min(i, 32) * 16);
    REQUIRE(signal.slope == (i == 1 ? 127 : 0));
    REQUIRE(signal.nodes[15].current == 255);
    REQUIRE(signal.network[1].peak == 255);
    REQUIRE(signal.duty == 4);
  }
  REQUIRE(meter.counters().throttled == 35);
  entries = {};
  meter.advance(entries, false, false);
  REQUIRE(meter.state().severity == Severity::clear);
  REQUIRE(meter.state().duty == 16);
  for (bool inhibited : meter.state().throttle) {
    REQUIRE(!inhibited);
  }
  meter.reset();
  for (auto& item : entries) {
    item.ejected = true;
  }
  for (unsigned n = 0; n < 32; ++n) {
    meter.advance(entries, false);
  }
  REQUIRE(meter.state().imbalance == -512);
  REQUIRE(!meter.state().peak_imbalance);
}

void coloring() {
  Shaper shaper(geometry);
  Nodes<Attempt> traffic;
  traffic.fill({Quality::low, 15, true, true});
  Shaping config;
  config.alert = 7;
  shaper.advance(traffic, config);
  shaper.advance(traffic, config);
  REQUIRE(shaper.counters().green[0] == 2);
  REQUIRE(shaper.counters().consumed == 120);
  auto& tokens = shaper.balance(0, Quality::low);
  auto& response = shaper.output(0);
  REQUIRE(tokens.normal == 2 && tokens.burst == 34);
  shaper.advance(traffic, config);
  REQUIRE(response.color == Color::yellow && !response.alert);
  REQUIRE(tokens.normal == 2 && tokens.burst == 19 && tokens.debt == 15);
  shaper.advance(traffic, config);
  REQUIRE(response.color == Color::red && response.alert);
  REQUIRE(shaper.counters().red[0] == 1);
  REQUIRE(shaper.counters().denied[3] == 1);
  config.update = Rate{Quality::low, 20, 32, 100, 200, 2};
  traffic = {};
  shaper.advance(traffic, config);
  config.update.reset();
  shaper.advance(traffic, config);
  REQUIRE(tokens.normal == 7 && tokens.burst == 51 && !tokens.debt);
  REQUIRE(shaper.counters().periods == 1);
  traffic[3].cost = 16;
  check::rejects<std::out_of_range>([&] { shaper.advance(traffic, config); });
  check::rejects<std::out_of_range>([&] { shaper.output(4); });
  check::rejects<std::out_of_range>([&] { shaper.balance(5, Quality::normal); });
  config.update = Rate{Quality::low, 1, 1, 4096, 1, 0};
  check::rejects<std::out_of_range>([&] { shaper.advance({}, config); });
  REQUIRE(shaper.counters().updates == 1);
}

void history() {
  check::rejects([&] { Capture bad(geometry, 7); });
  check::rejects([&] { Capture bad(geometry, 20); });
  Capture ring(geometry, 8);
  CapturePolicy settings;
  Observation item;
  item.flit.emplace();
  for (unsigned i = 0; i < 30; ++i) {
    item.flit->payload[0] = i;
    CaptureAccess request;
    request.read = true;
    request.address = i % 8;
    ring.advance(item, settings, request);
    auto& response = ring.state().read;
    REQUIRE(response.valid == (i >= 8));
    if (response.valid) {
      REQUIRE(response.timestamp == i - 8);
      REQUIRE(response.data == i - 8);
    }
  }
  REQUIRE(ring.depth() == 8);
  REQUIRE(ring.state().wrapped);
  for (unsigned i = 0; i < 8; ++i) {
    REQUIRE(ring.at(i).data == 22 + i);
  }
  check::rejects<std::out_of_range>([&] { ring.at(8); });
  CaptureAccess request;
  request.clear = true;
  ring.advance({}, {}, request);
  REQUIRE(!ring.state().count && ring.state().cycle == 30);
  settings.filter.match_valid = false;
  settings.follow = 2;
  Observation fault;
  fault.deadlock = true;
  ring.advance(fault, settings);
  REQUIRE(ring.at(0).header.network == Network::escape);
  REQUIRE(ring.at(0).flags == 4 && ring.at(0).timestamp == 30);
  ring.advance({}, settings);
  ring.advance(item, settings);
  REQUIRE(!ring.state().frozen);
  ring.advance(item, settings);
  REQUIRE(ring.state().frozen && ring.state().count == 3);
  ring.advance(fault, settings);
  REQUIRE(ring.counters().dropped == 1);
  request.clear = false;
  request.resume = true;
  ring.advance({}, settings, request);
  REQUIRE(!ring.state().frozen);
  request.address = 8;
  check::rejects<std::out_of_range>([&] { ring.advance({}, {}, request); });
  ring.reset();
  REQUIRE(!ring.state().cycle && !ring.state().count);
}

} // namespace

void exercise() {
  topology();
  sensors();
  oldest();
  diversion();
  congested();
  coloring();
  history();
}

} // namespace monitor_check

int main() {
  return check::run("NoC controls native", monitor_check::exercise);
}

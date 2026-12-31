// SPDX-License-Identifier: Apache-2.0
#include "router/check.h"
#include "router/experiment.h"

#include <limits>

namespace router_check {

namespace {

void deficits() {
  Policy policy;
  policy.starvation = 0;
  policy.boost = 0;
  policy.weight = {};
  Arbiter arbiter(policy);
  Contention requests;
  for (unsigned i = 0; i < 4; ++i) {
    requests[i] = Candidate{static_cast<Quality>(i), 0, false};
  }
  for (size_t round = 0; round < 64; ++round) {
    for (unsigned q = 4; q-- > 0;) {
      for (unsigned n = 0; n <= q; ++n) {
        auto prior = arbiter.counters();
        auto winner = arbiter.advance(requests, policy, false);
        REQUIRE(winner && winner->tier == q);
        REQUIRE(prior.grants == arbiter.counters().grants);
        REQUIRE(prior.remaining == arbiter.counters().remaining);
        auto accepted = arbiter.advance(requests, policy, true);
        REQUIRE(accepted && accepted->index == q);
        REQUIRE(!accepted->promoted);
      }
    }
  }
  REQUIRE(arbiter.counters().reloads == 63);
  auto normal = arbiter.counters().remaining;
  policy.strict = true;
  requests[4] = Candidate{Quality::critical, 0, false};
  for (size_t i = 0; i < 30; ++i) {
    auto choice = arbiter.advance(requests, policy, true);
    REQUIRE(choice->service == Service::critical);
    REQUIRE(choice->index == (i % 2 ? 3u : 4u));
  }
  policy.starvation = 3;
  requests[0]->age = 3;
  requests[1]->escape = true;
  for (size_t i = 0; i < 30; ++i) {
    auto choice = arbiter.advance(requests, policy, true);
    REQUIRE(choice->index == i % 2);
    REQUIRE(choice->service == Service::escape);
  }
  REQUIRE(normal == arbiter.counters().remaining);
  requests[3]->age = 4096;
  check::rejects<std::out_of_range>([&] { arbiter.advance(requests, policy, true); });
  REQUIRE(normal == arbiter.counters().remaining);
}

void leases() {
  Grid<Demand> requests;
  Credits queues(geometry);
  auto credits = queues.state();
  for (auto& port : requests) {
    for (auto& lane : port) {
      lane.allocate = true;
    }
  }
  Allocator allocator;
  for (size_t i = 0; i < 100; ++i) {
    auto source = Lane::at(i % 25);
    auto first = allocator.advance(requests, {}, {}, credits, {}, true);
    REQUIRE(first.count == 1);
    REQUIRE(first.conflicts == 24);
    REQUIRE(first.grants[source.port][source.vc] == Network::request);
    auto& output = allocator.at(Direction::local, Network::request);
    REQUIRE(output.owner->index() == source.index());
    Grid<bool> release{};
    release[source.port][source.vc] = true;
    auto competing = allocator.advance(requests, release, {}, credits, {}, true);
    REQUIRE(competing.count == 0);
    REQUIRE(competing.conflicts == 25);
    REQUIRE(!allocator.busy());
  }
  Grid<bool> multicast{};
  multicast[terminal][0] = true;
  REQUIRE(allocator.advance(requests, {}, multicast, credits, {}, true).count == 0);
  REQUIRE(allocator.counters().blocked_multicast == 25);
  credits.pools[terminal][0].available = 0;
  REQUIRE(allocator.advance(requests, {}, {}, credits, {}, true).count == 0);
  REQUIRE(allocator.counters().blocked_empty == 25);
  requests[1][2].escape = true;
  auto granted = allocator.advance(requests, {}, {}, credits, {}, true);
  REQUIRE(granted.grants[1][2] == Network::escape);
  requests[2][2].output = static_cast<Direction>(5);
  requests[2][4].channel = static_cast<Network>(6);
  auto rejected = allocator.advance(requests, {}, {}, credits, {}, true);
  REQUIRE(rejected.rejected[2][2] == Rejection::invalid);
  REQUIRE(rejected.rejected[2][4] == Rejection::invalid);
}

void contention() {
  SwitchAllocator ports;
  Grid<Demand> offers;
  auto credits = Credits(geometry).state();
  for (auto& request : offers) {
    request[0].select = true;
    request[3].select = true;
  }
  for (size_t tick = 0; tick < 120; ++tick) {
    auto result = ports.advance(offers, credits, {});
    auto winner = result.crossings[terminal];
    REQUIRE(winner && winner->source.port == tick % directions);
    REQUIRE(winner->source.vc == ((tick / directions) % 2 ? 3u : 0u));
  }
  REQUIRE(ports.counters().conflicts == 4 * 120);
  REQUIRE(ports.incoming(Direction::west).grants[0] == 24);
  REQUIRE(ports.outgoing(Direction::local).grants[0] == 120);
  Stalls occupied{};
  occupied[terminal] = true;
  auto blocked = ports.advance(offers, credits, {}, occupied);
  REQUIRE(!mask(blocked.nominations));
  REQUIRE(ports.counters().conflicts == 4 * 120);
}

void fanout() {
  Replicator replication(site);
  Contenders input;
  auto& request = input.requests[terminal][0];
  request.valid = true;
  request.multicast = true;
  request.ports = 0x1b;
  check::rejects([&] { replication.advance(input, {}, {}, {}); });
  request.ports = 0x2b;
  check::rejects<std::out_of_range>([&] { replication.advance(input, {}, {}, {}); });
  request.ports = 0x1b;
  auto& head = input.heads[terminal][0];
  head.emplace();
  head->header.form = Form::single;
  head->header.receivers = 63;
  auto credits = Credits(geometry).state();
  credits.pools[0][0].available = 0;
  Grid<bool> held{};
  held[1][0] = true;
  Stalls busy{};
  busy[3] = true;
  auto event = replication.advance(input, credits, held, busy);
  REQUIRE(event.launched == 16);
  REQUIRE(event.empty == 1);
  REQUIRE(event.occupied == 10);
  REQUIRE(event.branches[terminal]->child == 16);
  auto& state = replication.state(Direction::local, Network::request);
  REQUIRE(state.locked && state.pending == 11);
  REQUIRE(replication.locked()->index() == 20);
  auto wait = replication.advance(input, credits, {}, {});
  REQUIRE(wait.launched == 10);
  REQUIRE(wait.reserved[terminal][0]);
  REQUIRE(wait.branches[1]->child == 36);
  REQUIRE(wait.branches[3]->child == 9);
  REQUIRE(state.partials == 2);
  auto stall = replication.advance(input, credits, {}, {});
  REQUIRE(!stall.launched);
  REQUIRE(replication.counters().stalls == 1);
  credits.pools[0][0].available = 1;
  auto last = replication.advance(input, credits, {}, {});
  REQUIRE(last.launched == 1);
  REQUIRE(last.done[terminal][0]);
  REQUIRE(!state.locked && !state.pending);
  REQUIRE(replication.counters().branches == 4);
  REQUIRE(replication.counters().retired == 1);
  REQUIRE(replication.counters().tails == 1);

  Crossings unicast;
  unicast[0] = Crosspoint{{terminal, 0}, Network::request, {}};
  unicast[3] = Crosspoint{{0, 5}, Network::response, {}};
  Crossbar matrix(geometry);
  REQUIRE(!mask(matrix.advance(input.heads, unicast, last.branches)));
  REQUIRE(matrix.counters().fault());
  REQUIRE(mask(matrix.counters().rejected) == 9);
  matrix.reset();
  REQUIRE(!matrix.counters().fault());
  auto packets = matrix.advance(input.heads, {}, wait.branches);
  REQUIRE(mask(packets) == 10);
  REQUIRE(packets[1]->header.multicast);
  REQUIRE(packets[3]->header.multicast);
  REQUIRE(matrix.counters().total() == 2);
}

void counters() {
  check::Random random(0x4402f20);
  Performance running;
  Accumulator accumulator;
  std::array<uint64_t, 10> values{};
  for (unsigned n = 0; n < 10000; ++n) {
    PerformanceBits::Words words;
    for (size_t i = 0; i < words.size(); ++i) {
      words[i] = random.next();
      values[i] += words[i];
    }
    auto before = running;
    running += Performance::unpack(PerformanceBits(words));
    REQUIRE(running.delta(before).pack().words() == words);
    accumulator.observe(running);
    REQUIRE(accumulator.value(&Performance::routed) == values[7]);
    REQUIRE(accumulator.value(&Performance::watchdog) == values[0]);
    REQUIRE(accumulator.value(&Performance::injected) == values[9]);
    REQUIRE(accumulator.samples() == n + 1);
  }
  check::rejects([&] { accumulator.value(nullptr); });
}

void boundary() {
  Experiment experiment;
  Router router(site);
  auto idle = run(router, experiment);
  REQUIRE(idle.drained && !idle.cycles);
  Segment item;
  item.length = 2;
  item.release = std::numeric_limits<uint64_t>::max();
  check::rejects([&] { experiment.append(Direction::local, item); });
  item.release = 4;
  item.interval = 0;
  check::rejects([&] { experiment.append(Direction::local, item); });
  item.interval = 1;
  item.length = 17;
  check::rejects([&] { experiment.append(Direction::local, item); });
  item.length = 16;
  item.identity.destination = geometry.point(5);
  item.identity.sequence = 15;
  experiment.append(Direction::local, item);
  check::rejects([&] { experiment.append(Direction::local, item); });
  REQUIRE(experiment.sources[terminal][1].data.header.sequence == 0);
  experiment.deadline = 19;
  check::rejects([&] { run(router, experiment); });
  experiment.deadline = 64;
  experiment.holds[1] = {{4, 25}, {11, 64}};
  check::rejects([&] { run(router, experiment); });
  experiment.holds[1] = {{4, 64}};
  auto stuck = run(router, experiment);
  REQUIRE(!stuck.drained && stuck.cycles == 64);
  REQUIRE(stuck.pending.credits_owed == 8);
  REQUIRE(stuck.pending.buffered == 8);
  REQUIRE(stuck.pending.active == 1);
  REQUIRE(stuck.pending.held_outputs == 1);
  REQUIRE(stuck.ports[1].withheld);
  experiment.deadline = 100;
  auto ok = run(router, experiment);
  REQUIRE(ok.drained && !ok.first_fault);
  REQUIRE(ok.final.routed == 16);
  REQUIRE(router.traffic().completed == 1);
  REQUIRE(ok.ports[1].received == 16);
  experiment.sources[terminal].back().data.header.id = 6;
  auto damaged = run(router, experiment);
  REQUIRE(damaged.first_fault.has_value());
  REQUIRE(router.intake().fault());
  router.reset();
  REQUIRE(!router.signals().alert);
  Arrivals malformed;
  malformed.refunds[0] = 32;
  check::rejects<std::out_of_range>([&] { router.advance(malformed); });
  REQUIRE(!router.busy());
}

void isolation() {
  Router router(site);
  Experiment plan;
  plan.isolate_multicast = true;
  Segment packet;
  packet.identity.destination = geometry.point(5);
  packet.identity.source = site.here();
  packet.identity.network = Network::snoop;
  packet.length = 6;
  packet.interval = 3;
  plan.append(Direction::local, packet);
  packet.identity.receivers = 48;
  packet.identity.route = Route::multicast;
  packet.identity.multicast = true;
  packet.release = 1;
  packet.identity.source = geometry.point(3);
  plan.append(Direction::west, packet);
  packet.release = 16;
  packet.identity.source = site.here();
  plan.append(Direction::local, packet);
  plan.holds[1] = {{0, 30}};
  size_t first = 0;
  size_t second = 0;
  auto result = run(router, plan, [&](uint64_t cycle, const Arrivals& input,
                                        const RouterSignals&, const Dispatch&) {
    for (size_t p = 0; p < directions; ++p) {
      if (input.packets[p]) {
        auto& h = input.packets[p]->header;
        if (h.starts() && h.multicast) {
          REQUIRE(cycle > 30);
          if (first) {
            REQUIRE(!second);
            second = cycle;
          } else {
            first = cycle;
          }
        }
      }
    }
  });
  REQUIRE(result.drained && !result.first_fault);
  REQUIRE(result.final.routed == 30);
  REQUIRE(result.final.branches == 24);
  REQUIRE(result.isolated == 2);
  // Both packets are already past all of their release edges
  // when the credit hold drains. They enter back to back in six
  // cycles each, with four edge cycles to release each barrier.
  REQUIRE(first == 36 && second == 46);
  REQUIRE(result.exclusive_cycles == 20);
  REQUIRE(result.waiting_for_idle == first - 1);
  REQUIRE(result.ports[terminal].inhibited && result.ports[3].inhibited);
  auto& stream = plan.sources[terminal];
  auto clean = stream.back().data;
  stream.back().data.header.die = !clean.header.die;
  stream.back().data = encode(stream.back().data).flit;
  check::rejects([&] { plan.validate(); });
  plan.isolate_multicast = false;
  REQUIRE(plan.validate() == 18);
  plan.isolate_multicast = true;
  stream.back().data = clean;
  stream.back().data.header.id ^= 1;
  check::rejects([&] { plan.validate(); });
  stream.pop_back();
  check::rejects([&] { plan.validate(); });
  plan.isolate_multicast = false;
  REQUIRE(plan.validate() == 17);
}

void patterns() {
  check::Random random(0x05030103);
  for (uint32_t depth : {4, 8, 16}) {
    for (uint32_t x = 1; x <= 4; ++x) {
      for (uint32_t y = 1; y <= 4; ++y) {
        Geometry grid(x, y, depth);
        for (uint32_t node = 0; node < grid.size(); ++node) {
          Location position(grid, node);
          Router router(position);
          Experiment plan;
          Compass<std::vector<Flit>> expected;
          Segment packet;
          packet.identity.source = position.here();
          packet.identity.network = Network::data;
          for (uint32_t count = 0; count < 16; ++count) {
            packet.identity.destination = grid.point(random.next() % grid.size());
            packet.identity.id = count;
            packet.length = 1 + random.next() % 16;
            packet.payload = random.bytes<Block>();
            auto route = position.route(Direction::local, packet.identity, true, false);
            auto& queue = expected[number(route.assignment.output)];
            auto& stream = plan.sources[terminal];
            size_t before = stream.size();
            plan.append(Direction::local, packet);
            packet.release += packet.length;
            for (size_t i = before; i < stream.size(); ++i) {
              queue.push_back(stream[i].data);
            }
          }
          plan.delay = {4, 3, 17, 4, 9};
          Compass<size_t> seen{};
          auto outcome = run(router, plan, [&](uint64_t, const Arrivals&, const RouterSignals& pins,
                                               const Dispatch&) {
            for (size_t p = 0; p < directions; ++p) {
              if (pins.flits[p]) {
                auto& wanted = expected[p].at(seen[p]++);
                REQUIRE(pack(pins.flits[p]).words() == pack(wanted).words());
              }
            }
          });
          REQUIRE(outcome.drained);
          REQUIRE(!outcome.first_fault);
          REQUIRE(outcome.final.routed == plan.validate());
          for (size_t p = 0; p < directions; ++p) {
            REQUIRE(seen[p] == expected[p].size());
          }
        }
      }
    }
  }
}

} // namespace

void exercise() {
  deficits();
  leases();
  contention();
  fanout();
  counters();
  boundary();
  isolation();
  patterns();
}

} // namespace router_check

int main() {
  return check::run("NoC router native", router_check::exercise);
}

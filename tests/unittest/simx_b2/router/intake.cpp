// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "b2/noc/protection.h"
#include "b2/router/budget.h"

#include <cstdlib>

namespace router_check {

namespace {

std::vector<Direction> reference(const Geometry& mesh, uint32_t source, uint32_t target, bool yx) {
  int dx = int(target % mesh.x()) - int(source % mesh.x());
  int dy = int(target / mesh.x()) - int(source / mesh.x());
  std::vector<Direction> path;
  path.insert(path.end(), std::abs(dx), dx > 0 ? Direction::east : Direction::west);
  path.insert(yx ? path.begin() : path.end(), std::abs(dy), dy > 0 ? Direction::south : Direction::north);
  return path;
}

void unicast() {
  for (uint32_t x = 1; x <= 4; ++x) {
    for (uint32_t y = 1; y <= 4; ++y) {
      Geometry mesh(x, y);
      Header head;
      for (uint32_t a = 0; a < x * y; ++a) {
        head.source = mesh.point(a);
        for (uint32_t b = 0; b < x * y; ++b) {
          head.destination = mesh.point(b);
          for (auto network : {Network::request, Network::snoop, Network::data, Network::escape}) {
            head.network = network;
            for (auto route : {Route::xy, Route::escape}) {
              head.route = route;
              bool escape = network == Network::escape || route == Route::escape;
              auto hops = reference(mesh, a, b, escape);
              Tree tree(mesh, head);
              REQUIRE(tree.counts().injections == 1);
              REQUIRE(tree.counts().links == hops.size());
              REQUIRE(tree.counts().max_hops == hops.size());
              REQUIRE(tree.order().size() == hops.size() + 1);
              REQUIRE(tree.at(b).delivers());
              REQUIRE(tree.reached() == 1u << b);
              REQUIRE(tree.path(b) == hops);
              for (auto& visit : tree.order()) {
                auto& assignment = visit.assignment;
                REQUIRE(Assignment::unpack(assignment.pack()).pack() == assignment.pack());
                REQUIRE(assignment.escape == escape);
                REQUIRE(assignment.channel == (escape ? Network::escape : network));
                REQUIRE(visit.targets == (1u << b));
              }
            }
          }
        }
      }
    }
  }
}

void multicast() {
  Geometry mesh(4, 4, 16);
  Header packet;
  packet.network = Network::snoop;
  packet.route = Route::multicast;
  packet.multicast = true;
  packet.form = Form::single;
  packet.source = mesh.point(5);
  auto& set = packet.receivers;
  std::array<std::vector<Direction>, 16> expected;
  for (uint32_t i = 0; i < mesh.size(); ++i) {
    expected[i] = reference(mesh, 5, i, false);
  }
  size_t total = 0;
  for (uint32_t target = 1; target <= UINT16_MAX; ++target) {
    check::cycle = target;
    set = target;
    Tree tree(mesh, packet);
    REQUIRE(tree.reached() == target);
    auto& counts = tree.counts();
    REQUIRE(counts.links + 1 == tree.order().size());
    REQUIRE(counts.links <= counts.replicated_hops);
    REQUIRE(counts.max_hops <= 4);
    REQUIRE((counts.forks > 0) == branches(set));
    size_t deliveries = 0;
    size_t length = 0;
    for (uint32_t i = 0; i < mesh.size(); ++i) {
      if ((target >> i) & 1) {
        REQUIRE(tree.path(i) == expected[i]);
        ++deliveries;
        length += expected[i].size();
      }
    }
    REQUIRE(deliveries == counts.deliveries);
    REQUIRE(length == counts.replicated_hops);
    for (auto& visit : tree.order()) {
      REQUIRE(tree.contains(visit.node));
      REQUIRE(tree.at(visit.node).depth == visit.depth);
      REQUIRE(visit.targets && (target & visit.targets) == visit.targets);
      if (visit.input != Direction::local) {
        REQUIRE(visit.header.parity == parity(visit.header.body() << 3));
        REQUIRE(tree.at(visit.origin).depth + 1 == visit.depth);
      }
    }
    total += counts.links;
  }
  std::cout << "All 65535 nonempty destination sets from node 5 traversed " << total << " directed links\n";
}

void malformed_routes() {
  Header h;
  h.source = site.here();
  h.destination = geometry.point(0);
  Tree path(geometry, h);
  REQUIRE(!path.contains(2));
  check::rejects<std::out_of_range>([&] { path.at(2); });
  check::rejects([&] { path.path(4); });
  h.form = Form::body;
  check::rejects([&] { Tree bad(geometry, h); });
  h.form = Form::head;
  h.route = Route::multicast;
  check::rejects([&] { Tree bad(geometry, h); });
  h.multicast = true;
  check::rejects([&] { Tree bad(geometry, h); });
  h.receivers = 64;
  check::rejects([&] { Tree bad(geometry, h); });
  h.receivers = 3;
  h.network = Network::escape;
  check::rejects([&] { Tree bad(geometry, h); });
  check::rejects([&] { child_header(h, h.network, {}, 0); });
  check::rejects([&] { Assignment::unpack(0xe000u); });
  auto invalid = static_cast<Direction>(7);
  check::rejects<std::out_of_range>([&] { port_bit(invalid); });
  check::rejects<std::out_of_range>([&] { opposite(invalid); });
  check::rejects<std::out_of_range>([&] { site.step(invalid); });
  check::rejects<std::out_of_range>([&] { site.route(invalid, h, true, false); });
  check::rejects([&] { Circuit c(invalid, Network::data); });
  check::rejects([&] { RouteUnit r(site, invalid); });
  Direction from = Direction::west;
  RouteUnit router(site, from);
  Channels<bool> required{};
  required[0] = true;
  Fronts heads;
  heads[0] = Flit{};
  auto result = router.advance(heads, required, {}, false);
  REQUIRE(!result[0].legal);
  REQUIRE(router.stats().illegal[0]);
  REQUIRE(router.stats().paths == 1);
  router.reset();
  REQUIRE(!router.stats().illegal[0]);
  REQUIRE(router.stats().paths == 0);
}

void malformed_packets() {
  check::rejects([&] { Ingress input(Geometry(1, 1, 7), Direction::north); });
  Ingress queue(geometry, Direction::local);
  check::rejects<std::out_of_range>([&] { queue.advance({}, 32); });
  queue.advance({}, 31);
  REQUIRE(queue.stats().dequeued == 0);
  REQUIRE(queue.signals().status[4].underflow);
  Flit item;
  item.header.network = static_cast<Network>(6);
  queue.advance(item, 0);
  REQUIRE(queue.signals().status[0].overflow);
  queue.reset();
  item.header.network = Network::request;
  item.header.sequence = 15;
  queue.advance(item, 0);
  for (unsigned i = 1; i < max_packet; ++i) {
    item.header.form = Form::body;
    item.header.sequence = i - 1;
    queue.advance(item, 1);
    auto lane = queue.signals().status[0];
    REQUIRE(!lane.length && !lane.sequence && !lane.framing);
  }
  item.header.id = 2;
  item.header.form = Form::tail;
  queue.advance(item, 1);
  REQUIRE(queue.signals().status[0].length);
  REQUIRE(queue.signals().status[0].sequence);
  queue.advance({}, 1);
  REQUIRE(!queue.signals().status[0].in_flight);
  REQUIRE(queue.busy());
  queue.advance({}, 0);
  REQUIRE(!queue.busy());
  queue.reset();
  for (unsigned i = 0; i <= geometry.depth(); ++i) {
    queue.advance(item, 0);
  }
  REQUIRE(queue.signals().status[0].overflow);
  REQUIRE(queue.signals().status[0].framing);
  REQUIRE(queue.signals().status[0].occupancy == geometry.depth());
  queue.reset();
  item.header.form = Form::single;
  item.header.multicast = true;
  queue.advance(item, 0);
  REQUIRE(queue.signals().status[0].framing);
}

void counters() {
  Credits credits(geometry);
  Transfers tx;
  tx.sent[3] = Network::escape;
  for (unsigned i = 0; i < geometry.depth(); ++i) {
    credits.advance(tx);
  }
  auto& pool = credits.state().pools[3][4];
  REQUIRE(pool.empty() && pool.low && !pool.fault);
  tx.returns[3] = 16;
  credits.advance(tx);
  REQUIRE(pool.available == 1 && pool.underflow && pool.fault);
  REQUIRE(credits.state().stalls == 1);
  credits.reset();
  tx.sent[3].reset();
  credits.advance(tx);
  REQUIRE(pool.full() && pool.overflow && pool.fault);
  credits.reset();
  tx = {};
  tx.sent[3] = static_cast<Network>(7);
  REQUIRE(credits.signals(tx).pools[3][0].fault);
  REQUIRE(!credits.state().pools[3][0].fault);
  credits.advance(tx);
  REQUIRE(credits.state().pools[3][0].underflow);
  tx.returns[1] = 255;
  check::rejects<std::out_of_range>([&] { credits.advance(tx); });

  Watchdog monitor;
  Grid<Demand> pending{};
  for (auto& port : pending) {
    for (auto& q : port) {
      q.valid = true;
      q.state = State::waiting;
      q.age = 256;
    }
  }
  pending[0][0].multicast = true;
  pending[0][1].escape = true;
  Threshold ready{true, 0, 1, 1};
  monitor.advance(pending, ready);
  REQUIRE(monitor.state().promoted(0, 2));
  REQUIRE(monitor.state().alert && monitor.state().port_warning == 31);
  REQUIRE(monitor.state().oldest_port == 0 && monitor.state().oldest_channel == 0);
  for (unsigned i = 0; i < 4; ++i) {
    monitor.advance(pending, ready);
    REQUIRE(!monitor.state().promotion);
  }
  pending[4][4].age = 4095;
  monitor.advance(pending, ready);
  REQUIRE(monitor.state().promoted(4, 4));
  REQUIRE(monitor.state().trips == 1);
  REQUIRE(monitor.state().occupied == 6);
  pending[1][1].age = 4096;
  check::rejects<std::out_of_range>([&] { monitor.advance(pending, ready); });
  check::rejects([&] { Watchdog invalid(16); });
}

void branching() {
  Intake unit(site);
  Arrivals input;
  input.packets[0] = encode(Flit{}).flit;
  input.packets[4] = Flit{};
  input.packets[4]->header.sequence = 16;
  check::rejects<std::out_of_range>([&] { unit.advance(input, {}); });
  REQUIRE(!unit.busy());
  input.packets[4].reset();
  Resolution decision;
  decision.allocated[2][3] = static_cast<Network>(9);
  check::rejects<std::out_of_range>([&] { unit.advance(input, decision); });
  REQUIRE(!unit.busy());
  Flit next;
  next.header.form = Form::single;
  next.header.source = site.here();
  next.header.destination = site.here();
  for (size_t p = 0; p < directions; ++p) {
    next.header.network = static_cast<Network>(p);
    input.packets[p] = encode(next).flit;
  }
  unit.advance(input, {});
  unit.advance({}, {});
  REQUIRE(unit.busy() && !unit.fault());
  decision = {};
  for (size_t p = 0; p < directions; ++p) {
    decision.allocated[p][p] = static_cast<Network>(p);
  }
  unit.advance({}, decision);
  for (size_t p = 0; p < directions; ++p) {
    REQUIRE(unit.signals(0).requests[p][p].select);
    decision.allocated[p][p].reset();
    decision.switched[p][p] = true;
  }
  auto releases = unit.releases(unit.signals(0), decision);
  unit.advance({}, decision);
  for (size_t p = 0; p < directions; ++p) {
    REQUIRE(releases[p][p]);
    REQUIRE(unit.signals(0).refunds[p] == (1u << p));
  }
  REQUIRE(unit.busy() && !unit.fault());
  unit.advance({}, {});
  REQUIRE(!unit.busy());
  input.packets[3]->header.destination = geometry.point(0);
  input.packets[3] = encode(*input.packets[3]).flit;
  unit.advance(input, {});
  unit.advance({}, {});
  REQUIRE(unit.fault());
  unit.reset();
  REQUIRE(!unit.fault() && !unit.busy());
}

void projected_load() {
  LinkBudget budget(geometry);
  REQUIRE(!budget.bottleneck());
  Messages group;
  group.request = Request{};
  group.request->op = Operation::put_modified;
  group.response = Response{};
  group.response->op = Reply::shared;
  group.response->destination = 5;
  group.snoop = Snoop{};
  group.snoop->receivers = (1u << 2) | (1u << 5);
  group.snoop->op = Probe::shared;
  const auto& origin = budget.node(0);
  const auto& total = budget.totals();
  budget.add(0, group, {}, 7);
  REQUIRE(&origin == &budget.node(0));
  REQUIRE(origin.injected.flits == 35);
  REQUIRE(total.injections == 21 && total.deliveries == 28);
  REQUIRE(total.injected_flits == 35 && total.delivered_flits == 42);
  REQUIRE(total.link_flits == 63 && total.separate_link_flits == 77);
  REQUIRE(total.avoided() == 14);
  REQUIRE(total.replication_sites == 7 && total.longest == 3);
  auto& east = budget.node(0).outputs[number(Direction::east)];
  REQUIRE(east.flits == 21 && east.packets == 14);
  REQUIRE(east.by_channel[number(Network::snoop)] == 7);
  REQUIRE(east.by_quality[unsigned(Quality::critical)] == 14);
  REQUIRE(budget.node(0).to_node[0] == 14);
  REQUIRE(budget.node(0).to_node[2] == 7);
  REQUIRE(budget.node(0).to_node[5] == 21);
  REQUIRE(budget.vertical_cut(2, true) == 21);
  REQUIRE(budget.vertical_cut(1, true) == 21);
  REQUIRE(budget.horizontal_cut(1, true) == 21);
  REQUIRE(budget.vertical_cut(2, false) == 0);
  REQUIRE(budget.horizontal_cut(1, false) == 0);
  REQUIRE(budget.bottleneck()->node == 0);
  REQUIRE(!budget.bottleneck()->egress);
  REQUIRE(budget.bottleneck()->ticks == 35);
  auto over = budget.exceeding(20);
  REQUIRE(over.size() == 5 && over.front().ticks == 35 && over.back().ticks == 21);

  group.response->source = 2;
  check::rejects([&] { budget.add(0, group); });
  REQUIRE(total.injected_flits == 35 && total.delivered_flits == 42);
  check::rejects([&] { budget.add(0, {}); });
  check::rejects<std::out_of_range>([&] { budget.horizontal_cut(0, true); });
  check::rejects<std::out_of_range>([&] { budget.vertical_cut(3, true); });

  Header packet;
  packet.source = geometry.point(5);
  packet.route = Route::escape;
  packet.form = Form::single;
  budget.add(packet, 1, 41);
  REQUIRE(budget.horizontal_cut(1, false) == 41);
  REQUIRE(budget.vertical_cut(1, false) == 41);
  REQUIRE(budget.node(5).outputs[0].by_channel[number(Network::escape)] == 41);
  REQUIRE(budget.bottleneck()->egress == Direction::local && budget.bottleneck()->ticks == 55);
  check::rejects([&] { budget.add(packet, 2); });
  budget.reset();
  REQUIRE(budget.exceeding(0).empty());
  check::rejects<std::overflow_error>([&] { budget.add(packet, 1, UINT64_MAX); });
  REQUIRE(!budget.bottleneck());
  packet.destination = packet.source;
  budget.add(packet, 1, UINT64_MAX);
  check::rejects<std::overflow_error>([&] { budget.add(packet, 1); });
  REQUIRE(budget.totals().deliveries == UINT64_MAX && budget.totals().link_flits == 0);
}

void timed_out() {
  Circuit lane(Direction::local, Network::request);
  Link item = Flit{};
  auto route = site.route(Direction::local, item->header, false, false);
  lane.advance(item, {}, {}, {}, false);
  REQUIRE(lane.signals(item, false, 0).state == State::routing);
  lane.advance(item, route, {}, {}, false);
  for (unsigned i = 0; i < 4100; ++i) {
    lane.advance(item, route, {}, {}, false);
  }
  auto result = lane.signals(item, false, 10);
  REQUIRE(result.age == 4095 && result.quality == Quality::normal);
  REQUIRE(lane.counters().stalled == 4100);
  lane.advance(item, route, {}, {}, true);
  REQUIRE(lane.signals(item, false, 10).escape);
  lane.advance(item, route, Grant{Network::escape}, {}, false);
  Grant grant{{}, true, false, true};
  lane.advance(item, {}, grant, {}, false);
  item->header.form = Form::tail;
  ++item->header.id;
  lane.advance(item, {}, grant, {}, false);
  REQUIRE(lane.signals(item, false, 10).fault);
}

} // namespace
} // namespace router_check

int main() {
  return check::run("Router ingress native", [] {
    router_check::unicast();
    router_check::multicast();
    router_check::malformed_routes();
    router_check::malformed_packets();
    router_check::counters();
    router_check::branching();
    router_check::projected_load();
    router_check::timed_out();
  });
}

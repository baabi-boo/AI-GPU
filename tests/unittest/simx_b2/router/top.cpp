// SPDX-License-Identifier: Apache-2.0
#include "router/check.h"
#include "router/experiment.h"
#include "VRouter.h"

#include <string_view>

namespace router_check {

void decisions();
void replication();

namespace {

uint32_t refunds(const Compass<uint8_t>& values) {
  uint32_t result = 0;
  for (size_t p = 0; p < directions; ++p) {
    result |= uint32_t{values[p]} << (p * virtual_channels);
  }
  return result;
}

void present(VRouter& dut, const Arrivals& input) {
  dut.qos_cfg = input.policy.pack();
  dut.escape_en = input.escape;
  dut.out_credit_ret = refunds(input.refunds);
  write_heads(dut.in_flit, input.packets);
  dut.eval();
}

void compare(const VRouter& dut, const RouterSignals& pins) {
  REQUIRE(dut.vc_busy_out == flags(pins.occupied));
  REQUIRE(dut.in_credit_ret == refunds(pins.refunds));
  REQUIRE(dut.starvation_alert == pins.alert);
  auto words = pins.performance.pack().words();
  for (size_t i = 0; i < words.size(); ++i) {
    REQUIRE(dut.perf_cnt_out[i] == words[i]);
  }
  for (size_t p = 0; p < directions; ++p) {
    verify(dut.out_flit, p, pins.flits[p]);
  }
}

Outcome execute(VRouter& dut, const Experiment& plan) {
  Router model(site);
  Arrivals initial;
  initial.policy = plan.policy;
  initial.escape = plan.escape;
  present(dut, initial);
  check::reset(dut);
  auto result = run(model, plan, [&](uint64_t cycle, const Arrivals& input,
                                      const RouterSignals& output, const Dispatch&) {
    check::cycle = cycle;
    present(dut, input);
    compare(dut, output);
    check::edge(dut);
  });
  present(dut, initial);
  check::cycle = result.cycles;
  compare(dut, model.signals());
  return result;
}

void fork_wait(VRouter& dut, uint64_t release, bool isolated) {
  Experiment records;
  records.isolate_multicast = isolated;
  records.deadline = 24;
  Segment packet;
  auto& h = packet.identity;
  h.network = Network::snoop;
  h.source = site.here();
  h.destination = geometry.point(5);
  records.append(Direction::local, packet);
  packet.release = release;
  h.id = 1;
  h.route = Route::multicast;
  h.multicast = true;
  h.receivers = (1u << 5) | (1u << 4);
  h.source = geometry.point(3);
  records.append(Direction::west, packet);
  auto result = execute(dut, records);
  REQUIRE(result.final.branches == 2);
  REQUIRE(result.final.routed == 3);
  REQUIRE(result.ports[1].received == 2);
  REQUIRE(result.ports[terminal].received == 1);
  REQUIRE(result.pending.buffered == 0);
  REQUIRE(result.pending.credits_owed == 0);
  REQUIRE(result.pending.held_outputs == 0);
  REQUIRE(!result.first_fault);
  if (isolated) {
    REQUIRE(result.drained);
    REQUIRE(result.cycles == 11);
    REQUIRE(result.isolated == 1);
    REQUIRE(result.waiting_for_idle == 4);
    REQUIRE(result.exclusive_cycles == 5);
    REQUIRE(result.ports[3].inhibited == 4);
    REQUIRE(!dut.vc_busy_out);
  } else if (release == 2) {
    REQUIRE(!result.drained);
    REQUIRE(result.pending.active == 1);
    REQUIRE(dut.vc_busy_out == (1u << (number(Direction::west) * 5 + number(Network::snoop))));
  } else {
    REQUIRE(result.drained);
    REQUIRE(!result.pending.active);
  }
  std::cout << "west release " << release << " isolate " << isolated
            << " routed " << result.final.routed
            << " cycles " << result.cycles << " active " << result.pending.active
            << " busy 0x" << std::hex << dut.vc_busy_out << std::dec << "\n";
}

void unicast(VRouter& dut, check::Random& random) {
  uint64_t cycles = 0;
  uint64_t flits = 0;
  uint64_t congested = 0;
  for (size_t i = 0; i < 24; ++i) {
    Experiment plan;
    plan.deadline = 20000;
    plan.escape = i % 3 != 0;
    plan.policy.boost = random.next() % 32;
    plan.policy.strict = wires::coin(random);
    plan.policy.starvation = i % 2 ? 14 : 0;
    for (auto& w : plan.policy.weight) {
      w = random.next() % 12;
    }
    for (size_t p = 0; p < directions; ++p) {
      auto port = static_cast<Direction>(p);
      uint64_t start = random.next() % 8;
      plan.delay[p] = 1 + random.next() % 24;
      plan.holds[p] = {{32, 99}, {302, 463}};
      for (size_t k = 0; k < 96; ++k) {
        Segment packet;
        packet.release = start;
        packet.length = 1 + random.next() % 15;
        packet.interval = 1 + random.next() % 3;
        packet.payload = random.bytes<Block>();
        auto& h = packet.identity;
        h.network = static_cast<Network>(random.next() % virtual_channels);
        h.quality = static_cast<Quality>(random.next() % 4);
        h.source = site.step(port).value_or(site.here());
        h.id = random.next();
        h.operation = random.next() % 32;
        do {
          h.destination = geometry.point(random.next() % geometry.size());
        } while (!site.route(port, h, plan.escape, false).legal);
        plan.append(port, packet);
        start += uint64_t{packet.interval} * (packet.length - 1) + random.next() % 3;
      }
    }
    auto result = execute(dut, plan);
    REQUIRE(result.drained);
    REQUIRE(!result.first_fault);
    REQUIRE(result.final.routed == plan.validate());
    REQUIRE(result.final.injected == plan.sources[terminal].size());
    REQUIRE(result.final.ejected == result.ports[terminal].received);
    REQUIRE(!result.final.branches);
    for (auto& port : result.ports) {
      congested += port.delayed;
    }
    flits += result.final.routed;
    cycles += result.cycles;
  }
  REQUIRE(congested > 10000);
  std::cout << "router unicast " << flits << " frames " << cycles
            << " cycles " << congested << " source waits\n";
}

void multicast(VRouter& dut, check::Random& random) {
  Experiment plan;
  plan.holds[terminal] = {{20, 250}, {400, 800}};
  plan.delay = {5, 7, 1, 9, 6};
  uint64_t sent = 0;
  uint64_t branches_expected = 0;
  for (size_t k = 0; k < 500; ++k) {
    Segment packet;
    packet.payload = random.bytes<Block>();
    packet.release = sent / 2;
    packet.length = 1 + random.next() % 12;
    auto& header = packet.identity;
    header.network = Network::snoop;
    header.source = site.here();
    header.id = random.next();
    header.route = Route::multicast;
    header.multicast = true;
    header.receivers = (random.next() & 63) | (1u << 4) | (1u << 5);
    header.destination = geometry.point(5);
    auto ports = site.split(header.receivers).ports;
    branches_expected += packet.length * __builtin_popcount(ports);
    plan.append(Direction::local, packet);
    sent += packet.length;
    auto other = packet;
    other.identity.network = Network::data;
    other.identity.multicast = false;
    other.identity.route = Route::xy;
    other.identity.receivers = 0;
    other.identity.source = geometry.point(3);
    plan.append(Direction::west, other);
    sent += packet.length;
  }
  auto result = execute(dut, plan);
  REQUIRE(result.drained);
  REQUIRE(!result.first_fault);
  REQUIRE(result.final.branches == branches_expected);
  REQUIRE(result.final.routed == sent / 2 + branches_expected);
  REQUIRE(result.final.stalls);
  plan.isolate_multicast = true;
  auto serial = execute(dut, plan);
  REQUIRE(serial.drained);
  REQUIRE(!serial.first_fault);
  REQUIRE(serial.final.routed == result.final.routed);
  REQUIRE(serial.final.branches == result.final.branches);
  REQUIRE(serial.isolated == 500);
  REQUIRE(serial.cycles > result.cycles);
  REQUIRE(serial.ports[3].inhibited && serial.exclusive_cycles);
  std::cout << "router mixed " << result.final.routed << " frames " << result.cycles
            << " cycles " << result.final.branches << " replicated, "
            << serial.cycles << " cycles with isolation\n";
}

} // namespace

void router(bool focused) {
  if (!focused) {
    decisions();
    replication();
  }
  VRouter dut;
  fork_wait(dut, 2, false);
  fork_wait(dut, 3, false);
  fork_wait(dut, 2, true);
  if (!focused) {
    check::Random random(0x84bbf1);
    unicast(dut, random);
    multicast(dut, random);
  }
  dut.final();
}

} // namespace router_check

int main(int argc, char** argv) {
  return check::run("NoC router differential", [=] {
    if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--waiting-multicast")) {
      throw std::invalid_argument("usage: router_rtl [--waiting-multicast]");
    }
    router_check::router(argc == 2);
  });
}

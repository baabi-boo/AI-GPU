// SPDX-License-Identifier: Apache-2.0
#include "router/check.h"
#include "router/allocation.h"
#include "VAllocate.h"
#include "VQos.h"
#include "VSwitch.h"

namespace router_check {

namespace {

Policy choose(check::Random& random) {
  Policy policy;
  policy.strict = wires::coin(random);
  policy.boost = random.next() % 5 ? random.next() : 0;
  policy.starvation = wires::coin(random) ? random.next() % 4096 : 0;
  for (auto& weight : policy.weight) {
    weight = random.next() % 16;
  }
  return policy;
}

void deficit(check::Random& random) {
  VQos dut;
  Policy policy;
  Arbiter arbiter;
  for (check::cycle = 0; check::cycle < 32000; ++check::cycle) {
    if (!(check::cycle % 97)) {
      policy = choose(random);
      dut.qos_cfg = policy.pack();
      if (!(check::cycle % (97 * 19))) {
        check::reset(dut);
        arbiter.reset(policy);
      }
    }
    bool ack = random.next() % 4;
    dut.grant_ack = ack;
    dut.reqs = 0;
    dut.req_qos = 0;
    dut.req_age = 0;
    dut.req_esc = 0;
    Contention lanes;
    for (size_t v = 0; v < virtual_channels; ++v) {
      if (!wires::coin(random)) {
        continue;
      }
      auto q = random.next() % 4;
      auto age = static_cast<uint16_t>(random.next() & (wires::coin(random) ? 127 : 4095));
      bool escape = !(random.next() % 8);
      lanes[v] = Candidate{static_cast<Quality>(q), age, escape};
      dut.reqs |= 1u << v;
      dut.req_qos |= q << (2 * v);
      dut.req_age |= uint64_t{age} << (12 * v);
      dut.req_esc |= unsigned(escape) << v;
    }
    dut.eval();
    auto winner = arbiter.advance(lanes, policy, ack);
    REQUIRE(dut.grant_valid == bool(winner));
    REQUIRE(dut.grant_onehot == (winner ? 1u << winner->index : 0u));
    REQUIRE(dut.grant_idx == (winner ? winner->index : 0u));
    REQUIRE(dut.grant_was_promoted == (winner && winner->promoted));
    check::edge(dut);
    auto& count = arbiter.counters();
    REQUIRE(dut.deficit_reloads_out == count.reloads);
    for (size_t q = 0; q < count.remaining.size(); ++q) {
      REQUIRE(field(dut.deficit_dbg_out, q, 6) == count.remaining[q]);
      REQUIRE(dut.qos_class_grants_out[q] == count.grants[q]);
    }
  }
  dut.final();
}

struct RandomGrid {
  Grid<Demand> demands{};
  CreditState credits;
  Stalls blocked{};
  Grid<bool> releases{};
  Grid<bool> forks{};
  Fields<75> ports;
  Fields<75> channels;
  Fields<300> ages;
  Fields<125> available;
  uint64_t service = 0;
  uint32_t escape = 0;
  uint32_t need = 0;

  explicit RandomGrid(check::Random& random) {
    bool contended = wires::coin(random);
    for (size_t p = 0; p < directions; ++p) {
      blocked[p] = !(random.next() % 6);
      for (size_t v = 0; v < virtual_channels; ++v) {
        size_t i = p * virtual_channels + v;
        auto& d = demands[p][v];
        d.select = d.allocate = wires::coin(random);
        d.output = static_cast<Direction>(random.next() % (contended ? 2 : directions));
        d.channel = static_cast<Network>(random.next() % virtual_channels);
        d.quality = static_cast<Quality>(random.next() % 4);
        d.age = random.next() % (wires::coin(random) ? 4096 : 160);
        d.escape = !(random.next() % 9);
        forks[p][v] = !(random.next() % 7);
        releases[p][v] = wires::coin(random);
        auto& amount = credits.pools[p][v].available;
        amount = random.next() % 5 ? 1 + random.next() % 16 : 0;
        ports.put(i * 3, 3, number(d.output));
        channels.put(i * 3, 3, number(d.channel));
        ages.put(i * 12, 12, d.age);
        available.put(i * 5, 5, amount);
        need |= unsigned(d.select) << i;
        service |= static_cast<uint64_t>(d.quality) << (2 * i);
        escape |= unsigned(d.escape) << i;
      }
    }
  }

  void drive(VAllocate& dut) const {
    dut.vc_need_vca = need;
    dut.req_qos = service;
    dut.req_in_escape = escape;
    dut.vc_tail_release = flags(releases);
    dut.mcast_vc_reserved = flags(forks);
    wires::drive(dut.req_out_port, ports);
    wires::drive(dut.req_out_vc, channels);
    wires::drive(dut.req_age, ages);
    wires::drive(dut.downstream_credits, available);
  }

  void drive(VSwitch& dut) const {
    dut.vc_need_swa = need;
    dut.effective_qos = service;
    dut.vc_in_escape = escape;
    dut.out_port_stalled = mask(blocked);
    wires::drive(dut.assigned_out_port, ports);
    wires::drive(dut.assigned_out_vc, channels);
    wires::drive(dut.vc_wait_age, ages);
    wires::drive(dut.downstream_credits, available);
  }
};

void allocate(VAllocate& dut, Allocator& allocator, const Policy& policy,
              const RandomGrid& input, bool enabled) {
  input.drive(dut);
  dut.escape_en = enabled;
  dut.age_boost_thresh = policy.boost;
  dut.starvation_limit = policy.starvation;
  dut.strict_critical_en = policy.strict;
  dut.eval();
  auto result = allocator.advance(input.demands, input.releases, input.forks,
                                  input.credits, policy, enabled);
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      size_t i = p * virtual_channels + v;
      auto& grant = result.grants[p][v];
      REQUIRE(field(dut.vc_alloc_grant, i) == bool(grant));
      REQUIRE(field(dut.vc_alloc_out_vc, i, 3) == number(grant.value_or(Network::request)));
    }
  }
  check::edge(dut);
  REQUIRE(dut.out_vc_reserved == flags(allocator.reservations()));
  REQUIRE(dut.vca_conflicts_out == allocator.counters().conflicts);
  REQUIRE(dut.vca_grants_out == allocator.counters().grants);
  auto& c = allocator.counters();
  REQUIRE(c.blocked_reserved + c.blocked_empty + c.blocked_multicast + c.displaced == c.conflicts);
}

void select(VSwitch& dut, SwitchAllocator& arbiter, const Policy& policy, const RandomGrid& input) {
  input.drive(dut);
  dut.qos_cfg = policy.pack();
  dut.eval();
  auto result = arbiter.advance(input.demands, input.credits, policy, input.blocked);
  REQUIRE(flags(result.granted) == dut.sw_grant_vc);
  REQUIRE(mask(result.crossings) == dut.xbar_out_valid);
  REQUIRE(mask(result.awards) == dut.swa_out_port_busy);
  for (size_t p = 0; p < directions; ++p) {
    auto& path = result.crossings[p];
    REQUIRE(field(dut.xbar_in_port_oh, p, 5) == (path ? 1u << path->source.port : 0u));
    REQUIRE(field(dut.xbar_in_vc_oh, p, 5) == (path ? 1u << path->source.vc : 0u));
    REQUIRE(field(dut.xbar_out_vc, p, 3) == (path ? number(path->network) : 0u));
  }
  check::edge(dut);
  auto c = arbiter.counters();
  REQUIRE(dut.swa_conflicts_out == c.conflicts);
  REQUIRE(dut.swa_grants_out == c.grants);
  REQUIRE(dut.swa_promoted_grants_out == c.promoted);
  REQUIRE(dut.swa_deficit_reloads_out == c.reloads);
  for (size_t p = 0; p < directions; ++p) {
    REQUIRE(dut.port_swa_grants_out[p] == c.per_port[p]);
  }
  for (size_t q = 0; q < c.per_class.size(); ++q) {
    REQUIRE(dut.swa_qos_grants_out[q] == c.per_class[q]);
  }
}

} // namespace

void decisions() {
  check::Random random(0xc40033);
  deficit(random);
  VAllocate leasing;
  VSwitch switching;
  Allocator allocator;
  SwitchAllocator arbiter;
  Policy policy;
  for (check::cycle = 0; check::cycle < 12000; ++check::cycle) {
    if (!(check::cycle % 271)) {
      policy = choose(random);
      if (!(check::cycle % (271 * 13))) {
        switching.qos_cfg = policy.pack();
        check::reset(switching);
        check::reset(leasing);
        allocator.reset();
        arbiter.reset(policy);
      }
    }
    RandomGrid input(random);
    allocate(leasing, allocator, policy, input, wires::coin(random));
    select(switching, arbiter, policy, input);
  }
  leasing.final();
  switching.final();
}

} // namespace router_check

// SPDX-License-Identifier: Apache-2.0
#include "router/check.h"
#include "router/crossbar.h"
#include "router/multicast.h"
#include "VCrossbar.h"
#include "VFork.h"
#include "VLatch.h"

namespace router_check {

namespace {

struct Input {
  Contenders pending;
  CreditState credits;
  Grid<bool> reserved{};
  Stalls switched{};
  Stalls blocked{};
  Crossings selections;
  Fields<25 * Frame::bits> frames;

  Input(check::Random& random, VFork& fork, VCrossbar& crossbar) {
    Fields<125> masks;
    Fields<125> depths;
    Fields<75> networks;
    crossbar.swa_valid = 0;
    crossbar.swa_in_port_oh = 0;
    crossbar.swa_in_vc_oh = 0;
    crossbar.swa_out_vc = 0;
    fork.vc_is_mcast = 0;
    fork.vc_valid = 0;
    for (size_t p = 0; p < directions; ++p) {
      blocked[p] = !(random.next() % 9);
      if (random.next() % 3 == 0) {
        auto port = random.next() % directions;
        auto lane = random.next() % virtual_channels;
        auto network = static_cast<Network>(random.next() % virtual_channels);
        switched[p] = true;
        selections[p] = Crosspoint{{port, lane}, network, {}};
        crossbar.swa_valid |= 1u << p;
        crossbar.swa_in_port_oh |= 1u << (p * directions + port);
        crossbar.swa_in_vc_oh |= 1u << (p * virtual_channels + lane);
        crossbar.swa_out_vc |= unsigned(number(network)) << (3 * p);
      }
      for (size_t v = 0; v < virtual_channels; ++v) {
        auto i = p * virtual_channels + v;
        auto flit = wires::flit(random);
        pending.heads[p][v] = flit;
        auto bits = pack(flit);
        for (size_t start = 0; start < Frame::bits; start += 32) {
          size_t n = std::min<size_t>(32, Frame::bits - start);
          frames.put(i * Frame::bits + start, n, bits.get(start, n));
        }
        auto& request = pending.requests[p][v];
        request.valid = random.next() % 6;
        request.multicast = wires::coin(random);
        request.ports = random.next() % 32;
        request.channel = static_cast<Network>(random.next() % virtual_channels);
        reserved[p][v] = !(random.next() % 8);
        auto& amount = credits.pools[p][v].available;
        amount = random.next() % 4;
        fork.vc_valid |= unsigned(request.valid) << i;
        fork.vc_is_mcast |= unsigned(request.multicast) << i;
        masks.put(5 * i, 5, request.ports);
        networks.put(3 * i, 3, number(request.channel));
        depths.put(5 * i, 5, amount);
      }
    }
    wires::drive(crossbar.in_head_flit, frames);
    wires::drive(fork.head_flit, frames);
    wires::drive(fork.assigned_mcast_pmask, masks);
    wires::drive(fork.assigned_out_vc, networks);
    wires::drive(fork.downstream_credits, depths);
    fork.swa_out_port_busy = mask(switched);
    fork.out_port_stalled = mask(blocked);
    fork.out_vc_reserved = flags(reserved);
  }
};

Forks fanout(Replicator& model, VFork& dut, const Input& input) {
  dut.eval();
  auto event = model.advance(input.pending, input.credits, input.reserved, input.switched, input.blocked);
  REQUIRE(dut.mcast_fork_done == flags(event.done));
  REQUIRE(dut.mcast_active == bool(event.chosen));
  REQUIRE(dut.mcast_xbar_valid == event.launched);
  REQUIRE(dut.mcast_out_vc_reserved == flags(event.reserved));
  for (size_t p = 0; p < directions; ++p) {
    auto& path = event.branches[p];
    REQUIRE(field(dut.mcast_xbar_in_port_oh, p, 5) == (path ? 1u << path->source.port : 0u));
    REQUIRE(field(dut.mcast_xbar_in_vc_oh, p, 5) == (path ? 1u << path->source.vc : 0u));
    REQUIRE(field(dut.mcast_xbar_out_vc, p, 3) == number(event.network));
    REQUIRE(field(dut.mcast_xbar_child_mask, p, 16) == (path ? *path->child : 0u));
    for (size_t v = 0; v < virtual_channels; ++v) {
      size_t i = p * virtual_channels + v;
      REQUIRE(field(dut.mcast_rem_pmask_dbg, i, 5) == event.remaining[p][v]);
    }
  }
  return event;
}

Compass<Link> route(Crossbar& model, VCrossbar& dut, VFork& fork,
                    const Input& input, const Forks& decision) {
  dut.mcast_valid = fork.mcast_xbar_valid;
  dut.mcast_in_port_oh = fork.mcast_xbar_in_port_oh;
  dut.mcast_in_vc_oh = fork.mcast_xbar_in_vc_oh;
  dut.mcast_out_vc = fork.mcast_xbar_out_vc;
  for (size_t i = 0; i < 3; ++i) {
    dut.mcast_child_mask[i] = fork.mcast_xbar_child_mask[i];
  }
  dut.eval();
  auto output = model.advance(input.pending.heads, input.selections, decision.branches);
  REQUIRE(dut.xbar_flit_valid == mask(output));
  REQUIRE(!dut.xbar_select_err);
  for (size_t p = 0; p < directions; ++p) {
    verify(dut.xbar_flit, p, output[p]);
    if (output[p]) {
      REQUIRE(field(dut.xbar_flit_vc, p, 3) == number(output[p]->header.network));
    }
  }
  check::edge(dut);
  for (size_t p = 0; p < directions; ++p) {
    REQUIRE(dut.xbar_port_flits_out[p] == model.counters().per_output[p]);
  }
  for (size_t v = 0; v < virtual_channels; ++v) {
    REQUIRE(dut.xbar_vc_flits_out[v] == model.counters().per_channel[v]);
  }
  return output;
}

void latch_outputs(Latch& model, VLatch& dut, const Compass<Link>& output, const Stalls& stalls) {
  write_heads(dut.in_flit, output);
  dut.stall_in = mask(stalls);
  model.advance(output, stalls);
  dut.eval();
  check::edge(dut);
  const auto& result = model.output();
  auto& activity = model.counters();
  REQUIRE(dut.out_stalled == mask(stalls));
  REQUIRE(dut.egress_vc_fire == flags(result.firing()));
  REQUIRE(dut.ecc_ce_count_out == activity.correctable);
  REQUIRE(dut.ecc_ue_count_out == activity.uncorrectable);
  for (size_t p = 0; p < directions; ++p) {
    verify(dut.out_flit, p, result.flits[p]);
    REQUIRE(field(dut.hdr_ecc_err, p) == result.integrity[p].header);
    REQUIRE(field(dut.data_ecc_ce, p) == result.integrity[p].correctable);
    REQUIRE(field(dut.data_ecc_ue, p) == result.integrity[p].uncorrectable);
    REQUIRE(dut.port_egress_flits_out[p] == activity.launched[p]);
    REQUIRE(dut.port_stall_cycles_out[p] == activity.stalled[p]);
  }
}

} // namespace

void replication() {
  VCrossbar crossbar;
  VFork fork;
  VLatch latch;
  Replicator copies(site);
  Crossbar matrix(geometry);
  Latch registers;
  check::Random random(0x19068381);
  for (check::cycle = 0; check::cycle < 12000; ++check::cycle) {
    if (!(check::cycle % 1709)) {
      check::reset(crossbar);
      check::reset(latch);
      check::reset(fork);
      copies.reset();
      matrix.reset();
      registers.reset();
    }
    Input input(random, fork, crossbar);
    auto event = fanout(copies, fork, input);
    auto output = route(matrix, crossbar, fork, input, event);
    check::edge(fork);
    auto& c = copies.counters();
    REQUIRE(c.branches == fork.mcast_fork_events_out);
    REQUIRE(c.retired == fork.mcast_pkts_retired_out);
    REQUIRE(c.stalls == fork.mcast_credit_stall_out);
    latch_outputs(registers, latch, output, input.blocked);
  }
  crossbar.final();
  latch.final();
  fork.final();
}

} // namespace router_check

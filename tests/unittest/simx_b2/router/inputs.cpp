// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "VBuf.h"
#include "VRoute.h"
#include "VWest.h"

namespace router_check {

namespace {

void compare(const VBuf& dut, const Snapshot& state) {
  REQUIRE(dut.in_credit_ret == state.credits);
  REQUIRE(dut.enq_count_out == state.totals.enqueued);
  REQUIRE(dut.deq_count_out == state.totals.dequeued);
  REQUIRE(dut.ingress_ce_count_out == state.totals.correctable);
  REQUIRE(dut.ingress_ue_count_out == state.totals.uncorrectable);
  for (size_t v = 0; v < virtual_channels; ++v) {
    auto& head = state.heads[v];
    auto& status = state.status[v];
    verify(dut.head_flit, v, head);
    REQUIRE(field(dut.vc_valid, v) == bool(head));
    REQUIRE(field(dut.vc_full, v) == !status.free);
    REQUIRE(field(dut.vc_empty, v) == !head);
    REQUIRE(field(dut.vc_almost_full, v) == status.almost_full);
    REQUIRE(field(dut.vc_almost_empty, v) == status.almost_empty);
    REQUIRE(field(dut.vc_occupancy, v, 4) == status.occupancy);
    REQUIRE(field(dut.vc_peak_occupancy, v, 4) == status.peak);
    REQUIRE(field(dut.vc_free_slots, v, 4) == status.free);
    REQUIRE(field(dut.head_is_head, v) == (head && head->header.starts()));
    REQUIRE(field(dut.head_is_tail, v) == (head && head->header.ends()));
    REQUIRE(field(dut.vc_pkt_in_flight, v) == status.in_flight);
    REQUIRE(field(dut.vc_cut_through_rdy, v) == status.cut_through);
    REQUIRE(field(dut.overflow_err, v) == status.overflow);
    REQUIRE(field(dut.underflow_err, v) == status.underflow);
    REQUIRE(field(dut.framing_err, v) == status.framing);
    REQUIRE(field(dut.seq_err, v) == status.sequence);
    REQUIRE(field(dut.pkt_len_err, v) == status.length);
    REQUIRE(field(dut.ingress_hdr_ecc_err, v) == status.integrity.header);
    REQUIRE(field(dut.ingress_data_ce, v) == status.integrity.correctable);
    REQUIRE(field(dut.ingress_data_ue, v) == status.integrity.uncorrectable);
    REQUIRE(dut.vc_enq_counts[v] == status.enqueued);
    REQUIRE(dut.vc_deq_counts[v] == status.dequeued);
  }
}

void buffers() {
  Ingress input(geometry, Direction::local);
  VBuf dut;
  check::Random random(31201);
  check::reset(dut);
  size_t combined = 0;
  size_t refill = 0;
  size_t wraps = 0;
  for (check::cycle = 0; check::cycle < 22000; ++check::cycle) {
    if (check::cycle % 333 == 332) {
      check::reset(dut);
      input.reset();
    }
    auto start = input.signals();
    uint8_t pop = 0;
    for (size_t v = 0; v < virtual_channels; ++v) {
      if (start.heads[v] && random.next() % 7 == 0) {
        pop |= 1u << v;
      }
    }
    Link offered;
    if (random.next() % 11) {
      auto v = random.next() % virtual_channels;
      if (!start.status[v].free) {
        ++refill;
        pop |= 1u << v;
      }
      offered = wires::flit(random);
      offered->header.network = static_cast<Network>(v);
      if (random.next() % 3 == 1) {
        offered->header.parity = 0;
        offered->parity = 0;
      }
      wraps += start.status[v].enqueued > geometry.depth();
    }
    combined += branches(pop);
    wires::drive(dut.in_flit, pack(offered));
    dut.deq_en = pop;
    dut.eval();
    compare(dut, input.signals(offered));
    input.advance(offered, pop);
    check::edge(dut);
    compare(dut, input.signals(offered));
  }
  REQUIRE(combined > 500);
  REQUIRE(refill > 500);
  REQUIRE(wraps > 500);
  std::cout << "Buffer matched " << check::cycle << " edges with " << refill
            << " full refills and " << combined << " concurrent retirements\n";
}

template <typename Top>
void routes(Direction input) {
  Top dut;
  RouteUnit unit(site, input);
  check::reset(dut);
  check::Random random(32291);
  size_t illegal = 0;
  size_t forks = 0;
  size_t count = 0;
  for (check::cycle = 0; check::cycle < 8121; ++check::cycle) {
    Fronts heads;
    Channels<bool> required{};
    Channels<bool> promote{};
    bool escape = wires::coin(random);
    for (size_t i = 0; i < virtual_channels; ++i) {
      if (random.next() % 7) {
        heads[i] = wires::flit(random);
        auto& h = heads[i]->header;
        if (random.next() % 4 == 0) {
          h.multicast = true;
          h.route = Route::multicast;
          h.receivers = random.next() & 63;
        }
      }
      required[i] = wires::coin(random);
      promote[i] = wires::coin(random);
    }

    // Full combinational turn coverage. Suppress the deliberately
    // illegal request before sampling it at the assertion edge.
    auto candidates = unit.signals(heads, required, promote, escape);
    for (size_t i = 0; i < virtual_channels; ++i) {
      if (!candidates[i].legal) {
        ++illegal;
        required[i] = false;
      }
    }
    write_heads(dut.head_flit, heads);
    dut.vc_valid = mask(heads);
    dut.vc_need_route = mask(required);
    dut.esc_promote_en = mask(promote);
    dut.escape_en = escape;
    dut.eval();
    auto paths = unit.advance(heads, required, promote, escape);
    for (size_t v = 0; v < virtual_channels; ++v) {
      auto& path = paths[v];
      count += path.valid;
      forks += path.valid && branches(path.assignment.ports);
      REQUIRE(field(dut.route_valid, v) == path.valid);
      REQUIRE(field(dut.turn_legal_ok, v) == path.legal);
      REQUIRE(field(dut.route_info, v, 21) == path.assignment.pack());
      REQUIRE(field(dut.manhattan_dist, v, 5) == path.distance);
      REQUIRE(field(dut.lookahead_next_port, v, 3) == number(path.lookahead));
      REQUIRE(field(dut.mcast_child_mask_dbg, v, 16) == path.child);
    }
    check::edge(dut);
    auto& counters = unit.stats();
    REQUIRE(dut.routes_computed_out == counters.paths);
    REQUIRE(dut.esc_routes_computed_out == counters.escapes);
    REQUIRE(dut.mcast_routes_computed_out == counters.multicast);
    REQUIRE(dut.turn_illegal_err == mask(counters.illegal));
  }
  REQUIRE((illegal > 100) == (input != Direction::local));
  REQUIRE(forks > 100);
  std::cout << "Routes port " << unsigned(number(input)) << " matched " << count
            << " decisions with " << forks << " forks\n";
}

} // namespace

void inputs() {
  buffers();
  routes<VRoute>(Direction::local);
  routes<VWest>(Direction::west);
}

} // namespace router_check

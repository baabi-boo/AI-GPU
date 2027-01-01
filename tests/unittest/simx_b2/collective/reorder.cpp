// SPDX-License-Identifier: Apache-2.0
#include "collective/check.h"
#include "VReorder.h"

namespace collective_check {

namespace {

void compare(const VReorder& dut, const Reorder& model, const Admission& decision) {
  const auto& state = model.state();
  REQUIRE(dut.in_ready == decision.ready);
  REQUIRE(dut.rob_out_valid == state.output.valid);
  verify(dut.rob_out_flit, 0, state.output.held);
  REQUIRE(dut.gap_fault_alert_out == decision.fault);
  REQUIRE(dut.dup_seq_pulse_out == state.duplicate);
  REQUIRE(dut.stale_seq_pulse_out == state.stale);
  for (uint32_t n = 0; n < sites; ++n) {
    auto& stream = model.stream(n);
    REQUIRE(field(dut.expected_seq_out, n, 4) == stream.head);
    REQUIRE(field(dut.slot_valid_mask_out, n, 16) == stream.valid);
    REQUIRE(field(dut.stream_occ_out, n, 5) == stream.occupancy);
    REQUIRE(field(dut.stream_peak_occ_out, n, 5) == stream.peak);
    REQUIRE(field(dut.stream_max_gap_age_out, n, 16) == stream.max_age);
    REQUIRE(field(dut.stream_sack_mask_out, n, 8) == stream.acknowledgement());
    REQUIRE(field(dut.stream_seq_epochs_out, n, 16) == stream.epochs);
    REQUIRE(field(dut.gap_pending_out, n) == stream.gap());
    REQUIRE(field(dut.gap_timeout_err_out, n) == stream.fault);
  }
  const auto& totals = model.counters();
  REQUIRE(dut.in_order_retired_out == totals.retired);
  REQUIRE(dut.ooo_buffered_out == totals.buffered);
  REQUIRE(dut.dup_stale_drops_out == totals.dropped);
  REQUIRE(dut.gap_skips_total_out == totals.skip_edges);
  REQUIRE(dut.poison_retired_out == totals.poison);
  REQUIRE(dut.bypass_retired_out == totals.bypass);
  REQUIRE(dut.burst_drain_events_out == totals.bursts);
}

Admission step(VReorder& dut, Reorder& model, const Link& link, bool ready, OrderControl control) {
  dut.rob_en = control.enabled;
  dut.gap_timeout_cycles = control.timeout;
  dut.force_skip_on_timeout = control.skip;
  dut.flush_stream_valid = control.flush != 0;
  dut.flush_stream_mask = control.flush;
  dut.rob_out_ready = ready;
  wires::drive(dut.in_flit, pack(link));
  dut.eval();
  auto decision = model.inspect(link, ready, control);
  compare(dut, model, decision);
  check::edge(dut);
  auto committed = model.advance(link, ready, control);
  REQUIRE(committed.arrival == decision.arrival);
  ++check::cycle;
  return committed;
}

void directed(VReorder& dut, Reorder& model) {
  OrderControl control;
  control.skip = true;
  control.timeout = 1;
  Flit first;
  auto next = first;
  next.header.sequence = 1;
  step(dut, model, next, true, control);
  step(dut, model, {}, true, control);
  auto arrival = step(dut, model, first, true, control);
  REQUIRE(arrival.skip_conflict);
  REQUIRE(model.stream(0).head == 1);
  REQUIRE(model.stream(0).valid == 3);
  step(dut, model, {}, true, control);
  REQUIRE(model.state().output.visible()->header.sequence == 1);
  REQUIRE(model.stream(0).valid == 1);
  control.flush = 1;
  step(dut, model, {}, true, control);
  control.flush = 0;
  control.skip = false;
  for (unsigned sequence = 7; sequence > 0; --sequence) {
    next.header.sequence = sequence;
    step(dut, model, next, false, control);
  }
  step(dut, model, first, false, control);
  for (unsigned sequence = 0; sequence < 8; ++sequence) {
    step(dut, model, {}, true, control);
    REQUIRE(model.state().output.visible()->header.sequence == sequence);
  }
  REQUIRE(model.counters().bursts == 1);
}

} // namespace

void order() {
  VReorder dut;
  check::reset(dut);
  Reorder model(geometry);
  directed(dut, model);
  check::Random random(0xa315b32);
  uint32_t collisions = 0;
  for (unsigned i = 0; i < 48000; ++i) {
    OrderControl control;
    control.enabled = i % 113 < 90;
    control.flush = !(random.next() % 109) ? random.next() & 15 : 0;
    control.timeout = random.next() % 12;
    control.skip = coin(random);
    Link data;
    if (random.next() % 7) {
      auto flit = wires::flit(random);
      if (random.next() % 10) {
        uint32_t site = random.next() % sites;
        flit.header.source = geometry.point(site);
        if (coin(random)) {
          flit.header.sequence = model.stream(site).head;
        }
      }
      data = flit;
    }
    auto decision = step(dut, model, data, coin(random), control);
    collisions += decision.skip_conflict;
  }
  step(dut, model, {}, true, {});
  auto& totals = model.counters();
  REQUIRE(totals.bypass && totals.retired > totals.bypass);
  REQUIRE(totals.poison && totals.dropped && totals.bursts && collisions);
  std::cout << "Reorder " << totals.retired << " retired " << totals.bursts
            << " full-window grants " << collisions << " timeout collisions\n";
}

} // namespace collective_check

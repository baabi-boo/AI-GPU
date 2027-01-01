// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "VCredits.h"
#include "VEscape.h"

namespace router_check {

namespace {

void match(VCredits& dut, const CreditState& state) {
  for (size_t p = 0; p < directions; ++p) {
    const auto& counters = state.activity[p];
    REQUIRE(field(dut.port_empty_streak, p, 16) == counters.streak);
    REQUIRE(dut.port_rx_credits_ret[p] == counters.returned);
    REQUIRE(dut.port_tx_credits_used[p] == counters.consumed);
    for (size_t v = 0; v < virtual_channels; ++v) {
      size_t i = p * virtual_channels + v;
      auto& pool = state.pools[p][v];
      REQUIRE(field(dut.downstream_credits, i, 5) == pool.available);
      REQUIRE(field(dut.min_credit_watermark, i, 5) == pool.minimum);
      REQUIRE(field(dut.inflight_flits_est, i, 5) == pool.outstanding);
      REQUIRE(field(dut.credit_empty, i) == pool.empty());
      REQUIRE(field(dut.credit_low, i) == pool.low);
      REQUIRE(field(dut.credit_full, i) == pool.full());
      REQUIRE(field(dut.credit_fault, i) == pool.fault);
      REQUIRE(field(dut.credit_underflow_fault, i) == pool.underflow);
      REQUIRE(field(dut.credit_overflow_fault, i) == pool.overflow);
    }
  }
  REQUIRE(dut.all_credits_idle == state.balanced);
  REQUIRE(dut.credit_stall_cycles_out == state.stalls);
}

void credits() {
  VCredits dut;
  Credits model(geometry);
  check::reset(dut);
  check::Random random(67411);
  size_t simultaneous = 0;
  for (check::cycle = 0; check::cycle < 14107; ++check::cycle) {
    Transfers action;
    dut.flit_tx_vc = 0;
    dut.out_credit_ret = 0;
    auto& state = model.state();
    for (size_t p = 0; p < directions; ++p) {
      auto lane = random.next() % virtual_channels;
      bool send = !state.pools[p][lane].empty() && random.next() % 7;
      if (send) {
        action.sent[p] = static_cast<Network>(lane);
        dut.flit_tx_vc |= lane << (p * 3);
      }
      for (size_t v = 0; v < virtual_channels; ++v) {
        bool drain = check::cycle % 71 > 66;
        bool issue = drain || (random.next() % 9 == 0);
        if (issue && (!state.pools[p][v].full() || (send && v == lane))) {
          action.returns[p] |= 1u << v;
          simultaneous += send && v == lane;
        }
      }
      dut.out_credit_ret |= uint32_t{action.returns[p]} << (p * virtual_channels);
    }
    dut.flit_tx_valid = mask(action.sent);
    dut.eval();
    match(dut, model.signals(action));
    check::edge(dut);
    model.advance(action);
  }
  match(dut, model.state());
  REQUIRE(simultaneous > 1000);
  REQUIRE(model.state().stalls > 500);
  std::cout << "Credit controller matched " << check::cycle << " edges including "
            << simultaneous << " simultaneous sends and returns\n";

  check::reset(dut);
  model.reset();
  dut.flit_tx_vc = 0;
  dut.out_credit_ret = 0;
  for (check::cycle = 0; check::cycle < 65551; ++check::cycle) {
    Transfers action;
    if (check::cycle < geometry.depth()) {
      action.sent[0] = Network::request;
    }
    dut.flit_tx_valid = mask(action.sent);
    check::edge(dut);
    model.advance(action);
    REQUIRE(field(dut.port_empty_streak, 0, 16) == model.state().activity[0].streak);
  }
  REQUIRE(model.state().activity[0].streak == UINT16_MAX);
  match(dut, model.state());
}

void watchdog() {
  VEscape dut;
  check::reset(dut);
  Watchdog monitor;
  check::Random random(71359);
  for (check::cycle = 0; check::cycle < 25125; ++check::cycle) {
    Grid<Demand> requests{};
    Threshold threshold;
    threshold.available = random.next() & 31;
    threshold.reserved = random.next() & 31;
    threshold.enabled = wires::coin(random);
    threshold.limit = check::cycle % 5 ? random.next() & 4095 : random.next() & 7;
    dut.esc_credit_avail = threshold.available;
    dut.esc_vc_reserved = threshold.reserved;
    dut.escape_en = threshold.enabled;
    dut.starvation_limit = threshold.limit;
    dut.vc_valid = 0;
    dut.vc_busy = 0;
    dut.vc_in_escape = 0;
    dut.vc_is_mcast = 0;
    Fields<300> ages;
    for (size_t p = 0; p < directions; ++p) {
      for (size_t v = 0; v < virtual_channels; ++v) {
        size_t i = p * virtual_channels + v;
        auto& request = requests[p][v];
        request.state = wires::coin(random) ? State::waiting : State::idle;
        request.valid = wires::coin(random);
        request.escape = random.next() % 3 == 0;
        request.multicast = random.next() % 4 == 0;
        request.age = check::cycle % 9 ? random.next() & 4095 : threshold.limit;
        ages.put(12 * i, 12, request.age);
        dut.vc_valid |= request.valid << i;
        dut.vc_busy |= request.busy() << i;
        dut.vc_in_escape |= request.escape << i;
        dut.vc_is_mcast |= request.multicast << i;
      }
    }
    wires::drive(dut.vc_wait_age, ages);
    check::edge(dut);
    monitor.advance(requests, threshold);
    auto& alarm = monitor.state();
    REQUIRE(dut.starvation_alert == alarm.alert);
    REQUIRE(dut.port_starvation_alert == alarm.port_warning);
    REQUIRE(dut.max_wait_age_out == alarm.age);
    REQUIRE(dut.oldest_port_out == alarm.oldest_port);
    REQUIRE(dut.oldest_vc_out == alarm.oldest_channel);
    REQUIRE(dut.watchdog_trips_out == alarm.trips);
    REQUIRE(dut.esc_promotions_out == alarm.promotions);
    REQUIRE(dut.esc_active_cycles_out == alarm.occupied);
    uint32_t expected = 0;
    if (alarm.promotion) {
      auto [port, vc] = *alarm.promotion;
      expected = 1u << (port * virtual_channels + vc);
    }
    REQUIRE(dut.esc_promote_en == expected);
  }
  REQUIRE(monitor.state().trips > 250);
  REQUIRE(monitor.state().promotions > 1000);
  std::cout << "Escape controller matched " << check::cycle << " edges, "
            << monitor.state().trips << " warnings and " << monitor.state().promotions
            << " promotions\n";
}

} // namespace

void feedback() {
  credits();
  watchdog();
}

} // namespace router_check

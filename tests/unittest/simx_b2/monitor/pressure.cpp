// SPDX-License-Identifier: Apache-2.0
#include "monitor/check.h"
#include "monitor/shaper.h"
#include "VCongestion.h"
#include "VShaper.h"

namespace monitor_check {

namespace {

void congestion(check::Random& random) {
  Congestion model(geometry);
  VCongestion dut;
  check::reset(dut);
  Levels settings;
  ActivityMap nodes{};
  for (check::cycle = 0; check::cycle < 25000; ++check::cycle) {
    if (!(check::cycle % 71)) {
      settings = {};
      if (coin(random)) {
        settings.warn_high = random.next();
        settings.warn_low = random.next();
        settings.severe_high = random.next();
        settings.severe_low = random.next();
        settings.critical_high = random.next();
        settings.critical_low = random.next();
      }
    }
    dut.wm_elevated_hi = settings.warn_high;
    dut.wm_elevated_lo = settings.warn_low;
    dut.wm_severe_hi = settings.severe_high;
    dut.wm_severe_lo = settings.severe_low;
    dut.wm_crit_hi = settings.critical_high;
    dut.wm_crit_lo = settings.critical_low;
    bool enabled = random.next() % 40;
    bool blocked = !(random.next() % 41);
    dut.ecn_ctrl_en = enabled;
    dut.deadlock_alert_in = blocked;
    dut.node_inj_evt = 0;
    dut.node_ej_evt = 0;
    dut.node_vc_busy = 0;
    dut.node_starving_in = 0;
    auto bias = check::cycle % 128;
    for (size_t n = 0; n < sites; ++n) {
      auto& input = nodes[n];
      input.starvation = !(random.next() % 21);
      input.injected = bias < 29 || (bias < 100 && coin(random));
      input.ejected = bias >= 100 || (bias >= 29 && coin(random));
      vary(input.busy, random, bias < 30 ? 16 : random.next() % 17);
      input.active = by_network(input.busy);
      dut.node_inj_evt |= unsigned(input.injected) << n;
      dut.node_ej_evt |= unsigned(input.ejected) << n;
      dut.node_starving_in |= unsigned(input.starvation) << n;
      dut.node_vc_busy |= unsigned(mask(input.active)) << (n * virtual_channels);
    }
    wires::drive(dut.vc_busy_matrix, positions(nodes));
    dut.eval();
    model.advance(nodes, blocked, enabled, settings);
    check::edge(dut);
    const auto& state = model.state();
    REQUIRE(dut.ecn_level_out == static_cast<unsigned>(state.severity));
    REQUIRE(dut.dyn_inj_throttle_out == mask(state.throttle));
    REQUIRE(dut.pacing_duty_cycle_out == state.duty);
    REQUIRE(dut.net_imbalance_out == (state.imbalance & 4095));
    REQUIRE(dut.peak_imbalance_out == (state.peak_imbalance & 4095));
    REQUIRE(dut.pressure_slope_out == (state.slope & 255));
    for (size_t n = 0; n < sites; ++n) {
      REQUIRE(field(dut.node_pressure_out, n, 8) == state.nodes[n].current);
      REQUIRE(field(dut.node_peak_pressure_out, n, 8) == state.nodes[n].peak);
    }
    auto& c = model.counters();
    REQUIRE(dut.ecn_mark_events_out == c.marks);
    REQUIRE(dut.ecn_escalations_out == c.escalations);
    REQUIRE(dut.throttle_cycles_out == c.throttled);
    REQUIRE(dut.ecn_oscillations_out == c.oscillations);
    for (size_t v = 0; v < virtual_channels; ++v) {
      REQUIRE(field(dut.vn_pressure_out, v, 8) == state.network[v].current);
      REQUIRE(field(dut.vn_peak_pressure_out, v, 8) == state.network[v].peak);
      REQUIRE(field(dut.vn_ecn_level_out, v, 2) == static_cast<unsigned>(state.channel[v]));
      REQUIRE(dut.vn_severe_epochs_out[v] == c.severe[v]);
    }
    for (size_t level = 0; level < 4; ++level) {
      REQUIRE(dut.ecn_state_cycles_out[level] == c.duration[level]);
    }
  }
  for (auto duration : model.counters().duration) {
    REQUIRE(duration > 1000);
  }
  REQUIRE(model.counters().oscillations > 100);
  std::cout << "Congestion " << model.counters().escalations << " escalations "
            << model.counters().oscillations << " oscillations\n";
  dut.final();
}

void shape(check::Random& random) {
  VShaper dut;
  Policy qos = policy(random);
  Shaper model(geometry, qos);
  dut.qos_cfg = qos.pack();
  check::reset(dut);
  for (check::cycle = 0; check::cycle < 35000; ++check::cycle) {
    Shaping config;
    qos.strict = coin(random);
    config.strict = qos.strict;
    dut.qos_cfg = qos.pack();
    dut.shaper_en = config.enabled = random.next() % 20;
    config.backoff = static_cast<Severity>(random.next() % 4);
    dut.ecn_backoff_level = static_cast<unsigned>(config.backoff);
    dut.burst_debt_alert_thresh = config.alert = random.next() % 24;
    Rate rate;
    if (check::cycle > 5000 && !(random.next() % 29)) {
      rate.quality = static_cast<Quality>(random.next() % 4);
      rate.committed = random.next() % 24;
      rate.peak = random.next() % 41;
      rate.normal_cap = random.next() % (coin(random) ? 150 : 4096);
      rate.burst_cap = random.next() % (coin(random) ? 185 : 4096);
      rate.period = random.next() % (random.next() % 10 ? 12 : 256);
      config.update = rate;
    }
    dut.rate_cfg_valid = config.update.has_value();
    dut.rate_cfg_qos = static_cast<unsigned>(rate.quality);
    dut.rate_cfg_cir_step = rate.committed;
    dut.rate_cfg_pir_step = rate.peak;
    dut.rate_cfg_cbs_cap = rate.normal_cap;
    dut.rate_cfg_pbs_cap = rate.burst_cap;
    dut.rate_cfg_refill_period = rate.period;
    dut.inj_req_valid = 0;
    dut.inj_req_cost = 0;
    dut.inj_req_qos = 0;
    dut.inj_grant_ack = 0;
    Nodes<Attempt> attempts;
    for (size_t n = 0; n < sites; ++n) {
      auto& offer = attempts[n];
      offer.valid = random.next() % 4;
      offer.acknowledge = coin(random) ? model.output(n).allowed : coin(random);
      offer.cost = random.next() % 16;
      offer.quality = static_cast<Quality>(random.next() % 4);
      dut.inj_req_valid |= unsigned(offer.valid) << n;
      dut.inj_grant_ack |= unsigned(offer.acknowledge) << n;
      dut.inj_req_cost |= unsigned(offer.cost) << (n * 4);
      dut.inj_req_qos |= static_cast<unsigned>(offer.quality) << (n * 2);
    }
    dut.eval();
    model.advance(attempts, config);
    check::edge(dut);
    const auto& c = model.counters();
    REQUIRE(dut.refill_epochs_out == c.periods);
    REQUIRE(dut.backoff_cycles_out == c.backoff);
    REQUIRE(dut.total_tokens_debited_out == c.consumed);
    REQUIRE(dut.rate_cfg_updates_out == c.updates);
    for (size_t n = 0; n < sites; ++n) {
      const auto& response = model.output(n);
      REQUIRE(field(dut.inj_allow_out, n) == response.allowed);
      REQUIRE(field(dut.inj_color_out, n, 2) == static_cast<unsigned>(response.color));
      REQUIRE(field(dut.throttle_mask_out, n, 4) == mask(response.throttle));
      REQUIRE(field(dut.node_debt_alert_out, n) == response.alert);
      REQUIRE(field(dut.max_node_debt_out, n, 8) == c.peak_debt[n]);
      REQUIRE(dut.node_throttles_out[n] == c.denied[n]);
      for (size_t q = 0; q < 4; ++q) {
        auto& balance = model.balance(n, static_cast<Quality>(q));
        REQUIRE(field(dut.cir_empty_out, n * 4 + q) == !balance.normal);
        REQUIRE(field(dut.pir_empty_out, n * 4 + q) == !balance.burst);
      }
    }
    for (size_t q = 0; q < 4; ++q) {
      REQUIRE(dut.green_grants_out[q] == c.green[q]);
      REQUIRE(dut.yellow_grants_out[q] == c.yellow[q]);
      REQUIRE(dut.red_throttles_out[q] == c.red[q]);
      REQUIRE(dut.class_cir_empty_cycles_out[q] == c.empty[q]);
      REQUIRE(field(dut.min_class_tokens_out, q, 12) == c.low_water[q]);
    }
  }
  auto& totals = model.counters();
  REQUIRE(totals.green[1] && totals.yellow[1] && totals.red[1]);
  std::cout << "Token shaper " << totals.updates << " reconfigurations "
            << totals.consumed << " tokens debited\n";
  dut.final();
}

} // namespace

void pressure() {
  check::Random random(0xe2339af4);
  congestion(random);
  shape(random);
}

} // namespace monitor_check

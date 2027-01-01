// SPDX-License-Identifier: Apache-2.0
#include "monitor/check.h"
#include "monitor/advisor.h"
#include "monitor/age.h"
#include "VAdvisor.h"
#include "VAge.h"

namespace monitor_check {

namespace {

void age(check::Random& random) {
  AgeMatrix matrix;
  VAge dut;
  check::reset(dut);
  AgeRequests requests;
  AgePolicy config;
  for (check::cycle = 0; check::cycle < 28000; ++check::cycle) {
    bool stall = check::cycle >= 20000 && check::cycle < 25000;
    if (!stall && !(check::cycle % 43)) {
      config.consecutive = random.next() % 9;
      config.escalation = random.next() % 32;
      config.strict = coin(random);
    }
    dut.age_escalate_thresh = config.escalation;
    dut.hog_damp_limit = config.consecutive;
    dut.strict_oldest_mode = config.strict;
    if (stall) {
      requests.active = 31;
    } else if (!(check::cycle % 13)) {
      requests.active = random.next() & 0x1ffffff;
    } else {
      requests.active ^= 1u << (random.next() % 25);
    }
    requests.boost = coin(random) ? random.next() & 0x1ffffff : 0;
    dut.reqs = requests.active;
    dut.req_boost = requests.boost;
    dut.req_weight = 0;
    for (size_t i = 0; i < lane_count; ++i) {
      requests.weights[i] = random.next() % 4;
      dut.req_weight |= uint64_t{requests.weights[i]} << (2 * i);
    }
    bool acknowledge = !stall && random.next() % 7;
    dut.grant_ack = acknowledge;
    dut.eval();
    auto award = matrix.advance(requests, config, acknowledge);
    REQUIRE(dut.grant_valid == bool(award.grant));
    REQUIRE(dut.grant_idx_out == award.index);
    REQUIRE(dut.age_grant_out == award.grant);
    REQUIRE(dut.starving_mask_out == award.starving);
    REQUIRE(dut.max_wait_age_out == award.oldest);
    REQUIRE(dut.grant_escalated_out == award.escalated);
    check::edge(dut);
    auto& counts = matrix.counters();
    REQUIRE(dut.grants_total_out == counts.grants);
    REQUIRE(dut.hog_preemptions_out == counts.preemptions);
    REQUIRE(dut.escalations_total_out == counts.escalated);
    REQUIRE(dut.max_starve_streak_out == counts.longest);
    REQUIRE(dut.fairness_spread_out == counts.spread);
    for (size_t k = 0; k < 4; ++k) {
      REQUIRE(dut.wait_hist_buckets_out[k] == counts.histogram[k]);
    }
    for (size_t i = 0; i < lane_count; ++i) {
      REQUIRE(field(dut.per_req_grants_out, i, 16) == counts.served[i]);
    }
  }
  auto& c = matrix.counters();
  REQUIRE(matrix.peak(0) == 4095);
  REQUIRE(c.preemptions > 0);
  REQUIRE(c.longest > 4900);
  std::cout << "Age matrix " << c.grants << " grants " << c.escalated << " escalations\n";
  dut.final();
}

void advisor(check::Random& random) {
  VAdvisor dut;
  Advisor advisor(geometry);
  uint64_t decisions = 0;
  uint64_t diversions = 0;
  uint64_t promotions = 0;
  for (size_t p = 0; p < directions; ++p) {
    // A registered hint is checked against the current input
    // direction. Keep the physical input fixed between resets.
    dut.in_port = p;
    check::reset(dut);
    advisor.reset();
    for (check::cycle = 0; check::cycle < 5600; ++check::cycle) {
      auto config = policy(random);
      dut.qos_cfg = config.pack();
      Consultation query;
      query.valid = random.next() % 5;
      query.current = geometry.point(random.next() % 4);
      query.input = static_cast<Direction>(p);
      query.destination = geometry.point(random.next() % 4);
      if (!(random.next() % 13)) {
        query.destination.x = random.next() % 16;
        query.destination.y = random.next() % 16;
      }
      dut.req_valid = query.valid;
      dut.cur_coord = (query.current.x << 4) | query.current.y;
      dut.dst_coord = (query.destination.x << 4) | query.destination.y;
      query.network = static_cast<Network>(random.next() % 8);
      dut.in_vn = number(query.network);
      dut.pkt_wait_age = query.age = random.next() % (coin(random) ? 256 : 9);
      dut.deadlock_alert_in = query.deadlock = !(random.next() % 19);
      dut.adaptive_en = query.adaptive = random.next() % 4;
      dut.adaptive_hyst_margin = query.margin = coin(random) ? random.next() : 0;
      for (size_t n = 0; n < sites; ++n) {
        query.hot[n] = coin(random);
      }
      dut.mesh_hotspot_in = mask(query.hot);
      vary(query.busy, random, random.next() % 16);
      dut.vc_busy_in = router_check::flags(query.busy);
      Fields<125> credits;
      for (size_t i = 0; i < directions; ++i) {
        query.starvation[i] = !(random.next() % 11);
        for (size_t v = 0; v < virtual_channels; ++v) {
          uint8_t amount = coin(random) ? random.next() % 32 : random.next() % 3;
          query.credits[i][v] = amount;
          credits.put((i * virtual_channels + v) * 5, 5, amount);
        }
      }
      dut.port_starving_in = mask(query.starvation);
      wires::drive(dut.port_credits_in, credits);
      dut.eval();
      advisor.advance(query, config);
      check::edge(dut);
      const auto& result = advisor.output();
      REQUIRE(dut.hint_valid == result.valid);
      REQUIRE(dut.adaptive_port_hint == number(result.output));
      REQUIRE(dut.lookahead_port_hint_out == number(result.next));
      REQUIRE(dut.recommended_vc_out == number(result.channel));
      REQUIRE(dut.recommended_mode_out == static_cast<unsigned>(result.mode));
      REQUIRE(dut.escape_promote_out == result.promote);
      REQUIRE(dut.xy_turn_legal_out == result.legal);
      REQUIRE(dut.legal_port_mask_out == result.permitted);
      REQUIRE(dut.min_hops_rem_out == result.hops);
      REQUIRE(dut.minimal_path_cnt_out == result.paths);
      REQUIRE(dut.esc_reason_code_out == static_cast<unsigned>(result.reason));
      const auto& counts = advisor.counters();
      REQUIRE(dut.adaptive_decisions_out == counts.decisions);
      REQUIRE(dut.adaptive_diversions_out == counts.diverted);
      REQUIRE(dut.escape_promotions_out == counts.promotions);
      REQUIRE(dut.turn_blocks_out == counts.blocked);
      for (size_t i = 0; i < directions; ++i) {
        REQUIRE(field(dut.port_pressure_out, i, 8) == result.pressure[i]);
        REQUIRE(dut.port_select_cnt_out[i] == counts.selected[i]);
      }
      for (size_t i = 0; i < virtual_channels; ++i) {
        REQUIRE(field(dut.vn_pressure_out, i, 8) == result.load[i]);
      }
      for (size_t i = 0; i < counts.reasons.size(); ++i) {
        REQUIRE(dut.esc_reason_hist_out[i] == counts.reasons[i]);
      }
    }
    decisions += advisor.counters().decisions;
    diversions += advisor.counters().diverted;
    promotions += advisor.counters().promotions;
  }
  REQUIRE(diversions > 100);
  REQUIRE(promotions > 100);
  std::cout << "Advisor " << decisions << " decisions " << diversions
            << " diversions " << promotions << " escapes\n";
  dut.final();
}

} // namespace

void decisions() {
  check::Random random(0x5ac3834f);
  age(random);
  advisor(random);
}

} // namespace monitor_check

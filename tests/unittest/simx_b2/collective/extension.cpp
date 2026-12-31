// SPDX-License-Identifier: Apache-2.0
#include "collective/check.h"
#include "VExtension.h"

#include <string_view>

namespace collective_check {

namespace {

void drive(VExtension& dut, const ExtensionInput& input) {
  dut.die_id = input.die;
  dut.qos_cfg = input.policy.pack();
  wires::drive(dut.mesh_in_flit, pack(input.observed));
  dut.advisor_cur_coord = point(input.current);
  dut.advisor_dst_coord = point(input.destination);
  dut.advisor_in_port = number(input.input);
  Fields<lane_count * 5> credits;
  for (size_t i = 0; i < lane_count; ++i) {
    credits.put(5 * i, 5, input.credits[i / virtual_channels][i % virtual_channels]);
  }
  wires::drive(dut.port_credits_in, credits);
  wires::drive(dut.vc_busy_in, positions(input.activity));
  dut.node_inj_evt_in = 0;
  dut.node_ej_evt_in = 0;
  dut.node_qos_in = 0;
  dut.node_starving_in = 0;
  for (unsigned n = 0; n < sites; ++n) {
    const auto& event = input.activity[n];
    dut.node_inj_evt_in |= event.injected << n;
    dut.node_ej_evt_in |= event.ejected << n;
    dut.node_qos_in |= static_cast<unsigned>(event.quality) << (2 * n);
    dut.node_starving_in |= event.starvation << n;
  }
  dut.deadlock_alert_in = input.deadlock;
  dut.ecc_ue_alert_in = input.error;
  auto command = input.configure.value_or(TreeCommand{});
  dut.coll_cfg_valid = input.configure.has_value();
  dut.coll_cfg_group_id = command.group;
  dut.coll_cfg_op = static_cast<unsigned>(command.op);
  dut.coll_cfg_red_op = static_cast<unsigned>(command.reduction);
  dut.coll_cfg_dtype = static_cast<unsigned>(command.type);
  dut.coll_cfg_child_mask = command.children;
  dut.coll_cfg_member_mask = command.members;
  dut.coll_cfg_parent_coord = point(command.parent);
  dut.coll_cfg_is_root = command.root;
  dut.coll_cfg_scatter_slice = command.slice;
  dut.adaptive_en = input.adaptive;
  dut.shaper_en = input.shaping;
  auto rate = input.rate.value_or(RateStep{});
  dut.rate_cfg_valid = input.rate.has_value();
  dut.rate_cfg_qos = static_cast<unsigned>(rate.quality);
  dut.rate_cfg_cir_step = rate.committed;
  dut.rate_cfg_pir_step = rate.peak;
  dut.rob_en = input.reorder;
  dut.rob_flush_valid = input.flush != 0;
  dut.rob_flush_mask = input.flush;
  dut.ecn_ctrl_en = input.marking;
  dut.trace_capture_en = input.capture;
  dut.trace_clear_buf = input.trace.clear;
  dut.trace_freeze_on_wrap = input.freeze;
  dut.trace_unfreeze_pulse = input.trace.resume;
  dut.trace_rd_en = input.trace.read;
  dut.trace_rd_cursor_mode = input.trace.cursor;
  dut.trace_rd_addr = input.trace.address;
  dut.coll_out_ready = input.collective_ready;
  dut.rob_out_ready = input.reorder_ready;
  dut.age_grant_ack = input.acknowledge;
  dut.eval();
}

void compare(const VExtension& dut, const Extension& model, const ExtensionDecision& decision) {
  REQUIRE(dut.mesh_in_ready == decision.order.ready);
  REQUIRE(dut.age_grant_out == decision.award.grant);
  REQUIRE(dut.age_fair_spread_out == model.ages().counters().spread);
  REQUIRE(dut.rob_gap_fault_out == decision.order.fault);
  auto& collective = model.collectives();
  REQUIRE(dut.coll_out_valid == collective.output().valid);
  REQUIRE(dut.coll_active_mask_out == collective.flags().active);
  verify(dut.coll_out_flit, 0, collective.output().held);
  auto& order = model.reorder().state();
  REQUIRE(dut.rob_out_valid == order.output.valid);
  verify(dut.rob_out_flit, 0, order.output.held);
  auto& route = model.advisor().output();
  REQUIRE(dut.adaptive_port_hint == number(route.output));
  REQUIRE(dut.adaptive_vc_hint_out == number(route.channel));
  REQUIRE(dut.adaptive_la_hint_out == number(route.next));
  REQUIRE(dut.adaptive_esc_promo_out == route.promote);
  REQUIRE(dut.adaptive_legal_mask_out == route.permitted);
  REQUIRE(dut.adaptive_esc_reason_out == static_cast<unsigned>(route.reason));
  auto& control = model.congestion().state();
  REQUIRE(dut.ecn_level_out == static_cast<unsigned>(control.severity));
  REQUIRE(dut.ecn_press_slope_out == static_cast<uint8_t>(control.slope));
  for (uint32_t node = 0; node < sites; ++node) {
    REQUIRE(field(dut.throttle_mask_out, node, 4) == model.throttle(node));
    REQUIRE(field(dut.tb_node_debt_alert_out, node) == model.shaper().output(node).alert);
  }
  auto& trace = model.trace().state();
  REQUIRE(dut.trace_count_out == trace.count);
  REQUIRE(dut.trace_wrapped_out == trace.wrapped);
  REQUIRE(dut.trace_frozen_out == trace.frozen);
  REQUIRE(dut.trace_rd_valid_out == trace.read.valid);
  REQUIRE(dut.trace_rd_ts_out == trace.read.timestamp);
  auto bits = pack(Flit{trace.read.header, {}, 0});
  REQUIRE(dut.trace_rd_hdr_out[0] == bits.get(520, 32));
  REQUIRE(dut.trace_rd_hdr_out[1] == bits.get(552, 32));
  REQUIRE(dut.trace_rd_hdr_out[2] == bits.get(584, 5));
  REQUIRE(dut.trace_digest_out == model.trace().counters().digest);
  auto words = model.performance().pack().words();
  for (size_t i = 0; i < words.size(); ++i) {
    if (dut.adv_perf_out[i] != words[i]) {
      std::cerr << "Counter " << i << " RTL " << dut.adv_perf_out[i] << " model " << words[i] << '\n';
    }
    REQUIRE(dut.adv_perf_out[i] == words[i]);
  }
}

void sample(check::Random& random, unsigned i, ExtensionInput& data) {
  data.die = coin(random);
  data.policy = policy(random);
  data.current = geometry.point(random.next() % sites);
  data.destination = geometry.point(random.next() % sites);
  // Turn checking compares the last registered recommendation with
  // the current ingress. Leave a request bubble before changing it.
  data.input = static_cast<Direction>(i / 4400);
  for (auto& port : data.credits) {
    for (auto& credit : port) {
      credit = random.next() % 9;
    }
  }
  if (i % 4400 != 4399 && random.next() % 6) {
    data.observed = coin(random) ? packet(random) : wires::flit(random);
  }
  auto intensity = (i / 200) % 17;
  for (size_t n = 0; n < sites; ++n) {
    auto& event = data.activity[n];
    vary(event.busy, random, intensity);
    event.injected = i % 1024 < 500 || coin(random);
    event.ejected = coin(random);
    if (i % 1024 >= 500) {
      event.quality = static_cast<Quality>(random.next() % 4);
    } else {
      event.quality = Quality::low;
    }
    event.starvation = !(random.next() % 9);
  }
  if (!(random.next() % 31)) {
    auto& rate = data.rate.emplace();
    rate.quality = static_cast<Quality>(random.next() % 4);
    rate.committed = random.next() % 7;
    rate.peak = random.next() % 15;
  }
  if (!(random.next() % 5)) {
    data.configure = command(random);
  }
  data.deadlock = !(random.next() % 39);
  data.error = !(random.next() % 43);
  data.adaptive = coin(random);
  data.shaping = i % 431 < 400;
  data.reorder = i % 137 < 99;
  data.marking = i % 227 < 200;
  data.capture = random.next() % 4;
  data.freeze = coin(random);
  data.collective_ready = coin(random);
  data.reorder_ready = coin(random);
  data.acknowledge = coin(random);
  data.flush = random.next() % 37 ? 0 : random.next() % 16;
  data.trace.clear = !(random.next() % 283);
  data.trace.resume = !(random.next() % 53);
  data.trace.read = coin(random);
  data.trace.cursor = coin(random);
  data.trace.address = random.next() % 64;
}

Flit unit_contribution(uint32_t source) {
  Collectives leaf(geometry, source);
  TreeInput setup;
  setup.configure.emplace().depth = 1;
  leaf.advance(setup);
  TreeInput operand;
  operand.local.emplace().payload[0] = 1;
  leaf.advance(operand);
  leaf.advance({});
  REQUIRE(leaf.output().valid);
  return *leaf.output().held;
}

void repeated(bool defer) {
  Extension model(geometry);
  VExtension dut;
  drive(dut, {});
  check::reset(dut);
  auto step = [&](const ExtensionInput& input) {
    drive(dut, input);
    auto decision = model.signals(input);
    compare(dut, model, decision);
    check::edge(dut);
    model.advance(input);
    ++check::cycle;
    return decision;
  };

  ExtensionInput setup;
  auto& command = setup.configure.emplace();
  command.root = true;
  command.children = 6;
  // Fill the bypass register with a single GETS of line zero.
  Flit primer;
  primer.header.form = Form::single;
  primer.header.operation = static_cast<uint8_t>(Operation::get_shared);
  primer.payload[6] = primer.header.operation << 6;
  setup.observed = encode(primer).flit;
  REQUIRE(step(setup).order.ready);

  ExtensionInput input;
  auto first = unit_contribution(1);
  if (!defer) {
    input.observed = first;
  }
  input.reorder_ready = false;
  auto blocked = step(input);
  REQUIRE(blocked.collective == !defer && !blocked.order.ready);
  input.reorder_ready = true;
  input.observed = first;
  REQUIRE(step(input).order.ready);
  input.observed = unit_contribution(2);
  REQUIRE(step(input).order.ready);
  step({});
  REQUIRE(model.collectives().output().valid);
  unsigned result = model.collectives().output().held->payload[0];
  REQUIRE(result == (defer ? 2u : 3u));
  step({});
  REQUIRE(model.collectives().counters().arrivals == result);
  REQUIRE(model.reorder().counters().retired == 3);
  REQUIRE(!model.performance().uncorrectable);
  REQUIRE(!model.collectives().flags().error);
  REQUIRE(!model.collectives().flags().timeout);
  std::cout << (defer ? "Deferred" : "Held")
            << " accepted=2 observed=" << model.collectives().counters().arrivals
            << " sum=" << result << " uncorrectable=" << model.performance().uncorrectable << '\n';
}

void extension() {
  Extension model(geometry);
  VExtension dut;
  drive(dut, {});
  check::reset(dut);
  check::Random random(0x517865);
  unsigned stalled = 0;
  unsigned copies = 0;
  unsigned grants = 0;
  unsigned throttles = 0;
  for (check::cycle = 0; check::cycle < 22000; ++check::cycle) {
    ExtensionInput input;
    sample(random, check::cycle, input);
    drive(dut, input);
    auto decision = model.signals(input);
    compare(dut, model, decision);
    stalled += !decision.order.ready && decision.collective;
    copies += model.collectives().output().valid && input.collective_ready;
    grants += decision.award.grant && input.acknowledge;
    throttles += dut.throttle_mask_out != 0;
    check::edge(dut);
    auto actual = model.advance(input);
    REQUIRE(actual.order.ready == decision.order.ready);
  }
  REQUIRE(stalled && copies && grants && throttles);
  std::cout << "Fabric " << copies << " tree outputs " << stalled
            << " observed with reorder blocked " << grants << " awards "
            << throttles << " throttle cycles\n";
}

} // namespace

} // namespace collective_check

int main(int argc, char** argv) {
  if (argc == 2 && std::string_view(argv[1]) == "--blocked-replay") {
    return check::run("Fabric stall controls", [] {
      collective_check::repeated(false);
      collective_check::repeated(true);
    });
  }
  if (argc != 1) {
    std::cerr << "usage: collective_rtl [--blocked-replay]\n";
    return 1;
  }
  return check::run("NoC collectives differential", [] {
    collective_check::order();
    collective_check::tree();
    collective_check::repeated(false);
    collective_check::repeated(true);
    collective_check::extension();
  });
}

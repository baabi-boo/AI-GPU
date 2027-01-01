// SPDX-License-Identifier: Apache-2.0
#include "monitor/check.h"
#include "monitor/watch.h"
#include "VMetric.h"
#include "VWatch.h"

namespace monitor_check {

namespace {

void watch(check::Random& random) {
  MeshWatch monitor(geometry);
  VWatch dut;
  check::reset(dut);
  ActivityMap nodes{};
  Policy config;
  for (check::cycle = 0; check::cycle < 84000; ++check::cycle) {
    bool stretch = check::cycle > 16000;
    if (!stretch && check::cycle % 193 == 0) {
      config = policy(random);
    }
    dut.qos_cfg = config.pack();
    dut.starvation_alert_in = 0;
    dut.node_progress_in = 0;
    for (size_t n = 0; n < sites; ++n) {
      auto& activity = nodes[n];
      if (stretch) {
        activity = {};
        activity.busy[n][n + 1] = true;
      } else {
        if (!(random.next() % 11)) {
          vary(activity.busy, random, random.next() % 10);
        }
        activity.starvation = !(random.next() % 30);
        activity.progress = !(random.next() % 37);
      }
      dut.starvation_alert_in |= unsigned(activity.starvation) << n;
      dut.node_progress_in |= unsigned(activity.progress) << n;
    }
    wires::drive(dut.vc_busy_in, positions(nodes));
    dut.eval();
    monitor.advance(nodes, config);
    check::edge(dut);
    auto& state = monitor.state();
    REQUIRE(mask(state.escape) == dut.escape_en_out);
    REQUIRE(state.deadlock == dut.deadlock_alert);
    REQUIRE(state.first.node == dut.fault_node_id_out);
    REQUIRE(number(state.first.port) == dut.fault_port_id_out);
    REQUIRE(number(state.first.channel) == dut.fault_vc_id_out);
    REQUIRE(state.peak == dut.max_stall_cycles_out);
    REQUIRE(state.trips == dut.watchdog_trips_out);
  }
  REQUIRE(monitor.state().peak == UINT16_MAX);
  REQUIRE(monitor.state().trips > 10);
  std::cout << "Mesh watchdog " << monitor.state().trips << " trips through saturation\n";
  dut.final();
}

void metrics(check::Random& random) {
  VMetric dut;
  PerfMonitor monitor(geometry);
  check::reset(dut);
  for (check::cycle = 0; check::cycle < 10000; ++check::cycle) {
    NetworkTotals totals;
    dut.watchdog_trips_in = totals.trips = random.next();
    dut.max_stall_cycles_in = totals.max_wait = random.next();
    dut.link_active_in = 0;
    for (size_t n = 0; n < sites; ++n) {
      auto& item = totals.nodes[n];
      PerformanceBits::Words words;
      for (size_t i = 0; i < words.size(); ++i) {
        dut.router_perf_in[words.size() * n + i] = words[i] = random.next();
      }
      item.router = Performance::unpack(PerformanceBits(words));
      dut.niu_injected_in[n] = item.injected = random.next();
      dut.niu_ejected_in[n] = item.ejected = random.next();
      dut.niu_credit_stalls_in[n] = item.stalls = random.next();
      dut.niu_ecc_ce_in[n] = item.correctable = random.next();
      dut.niu_ecc_ue_in[n] = item.uncorrectable = random.next();
    }
    for (size_t l = 0; l < link_count(geometry); ++l) {
      auto& link = totals.links[l];
      link.active = !(random.next() % 8);
      dut.link_active_in |= unsigned(link.active) << l;
      dut.link_flit_cnt_in[l] = link.transfers = random.next();
      dut.link_err_cnt_in[l] = link.errors = random.next();
    }
    dut.eval();
    monitor.advance(totals);
    check::edge(dut);
    auto& state = monitor.state();
    auto packed = state.aggregate.pack().words();
    for (size_t i = 0; i < packed.size(); ++i) {
      REQUIRE(dut.perf_cnt_out[i] == packed[i]);
    }
    REQUIRE(dut.active_link_cycles_out == state.cycles_active);
    REQUIRE(dut.total_link_flits_out == state.link_transfers);
    REQUIRE(dut.link_hdr_errs_out == state.link_errors);
    REQUIRE(dut.peak_stall_cycles_out == state.peak_wait);
  }
  dut.final();
}

} // namespace

void exercise() {
  check::Random random(0x792043);
  watch(random);
  metrics(random);
  decisions();
  pressure();
  capture();
}

} // namespace monitor_check

int main() {
  return check::run("NoC controls differential", monitor_check::exercise);
}

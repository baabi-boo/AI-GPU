// SPDX-License-Identifier: Apache-2.0
#include "monitor/check.h"
#include "monitor/capture.h"
#include "VCapture.h"

namespace monitor_check {

namespace {

void drive(VCapture& dut, const Observation& event, const CapturePolicy& config,
           const CaptureAccess& access) {
  dut.capture_en = config.enabled;
  dut.freeze_on_wrap = config.freeze_on_wrap;
  dut.post_trig_depth = config.follow;
  dut.capture_holdoff_cycles = config.holdoff;
  auto& filter = config.filter;
  dut.filter_node_en = filter.node.has_value();
  dut.filter_node_id = filter.node.value_or(0);
  dut.filter_vn_mask = filter.networks;
  dut.filter_qos_en = filter.minimum.has_value();
  dut.filter_qos_min = static_cast<unsigned>(filter.minimum.value_or(Quality::low));
  dut.filter_op_en = filter.operation.has_value();
  dut.filter_coh_op = filter.operation.value_or(0);
  dut.trig_on_ecc_ue = filter.errors;
  dut.trig_on_deadlock = filter.deadlocks;
  dut.trig_on_poison = filter.poison;
  dut.trig_all_valid = filter.match_valid;
  dut.clear_buf = access.clear;
  dut.unfreeze_pulse = access.resume;
  dut.rd_en = access.read;
  dut.rd_addr = access.address;
  dut.rd_cursor_mode = access.cursor;
  dut.rd_cursor_reset = access.rewind;
  dut.ecc_ue_alert_in = event.error;
  dut.deadlock_alert_in = event.deadlock;
  dut.ecn_level_in = static_cast<unsigned>(event.congestion);
  wires::drive(dut.obs_flit, pack(event.flit));
  dut.eval();
}

void compare(const VCapture& dut, const Capture& model) {
  auto& state = model.state();
  REQUIRE(dut.rd_valid_out == state.read.valid);
  REQUIRE(dut.rd_timestamp_out == state.read.timestamp);
  REQUIRE(dut.rd_payload_lo_out == state.read.data);
  REQUIRE(dut.rd_trig_flags_out == state.read.flags);
  auto& h = state.read.header;
  auto bits = pack(Flit{h, {}, 0});
  REQUIRE(dut.rd_hdr_out[0] == bits.get(520, 32));
  REQUIRE(dut.rd_hdr_out[1] == bits.get(552, 32));
  REQUIRE(dut.rd_hdr_out[2] == bits.get(584, 5));
  REQUIRE(dut.rd_cursor_out == state.cursor);
  REQUIRE(dut.trace_count_out == state.count);
  REQUIRE(dut.high_watermark_out == state.count);
  REQUIRE(dut.wr_ptr_out == state.writer);
  REQUIRE(dut.first_trig_ptr_out == state.first);
  REQUIRE(dut.wrapped_out == state.wrapped);
  REQUIRE(dut.frozen_out == state.frozen);
  REQUIRE(dut.triggered_out == state.triggered);
  auto& totals = model.counters();
  REQUIRE(dut.src_seen_mask_out == totals.sources);
  REQUIRE(dut.ecc_trig_cnt_out == totals.errors);
  REQUIRE(dut.dl_trig_cnt_out == totals.deadlocks);
  REQUIRE(dut.total_captured_out == totals.captures);
  REQUIRE(dut.dropped_frozen_out == totals.dropped);
  REQUIRE(dut.trace_digest_out == totals.digest);
  for (size_t v = 0; v < virtual_channels; ++v) {
    REQUIRE(dut.vn_capture_cnt_out[v] == totals.network[v]);
  }
  for (size_t q = 0; q < totals.quality.size(); ++q) {
    REQUIRE(dut.qos_capture_cnt_out[q] == totals.quality[q]);
  }
}

} // namespace

void capture() {
  VCapture dut;
  Capture model(geometry);
  check::Random random(0x197d631);
  unsigned reads = 0;
  unsigned wraps = 0;
  unsigned faults = 0;
  check::reset(dut);
  for (check::cycle = 0; check::cycle < 50000; ++check::cycle) {
    Observation event;
    if (random.next() % 5) {
      event.flit = wires::flit(random);
    }
    event.error = !(random.next() % 51);
    event.deadlock = !(random.next() % 43);
    event.congestion = static_cast<Severity>(random.next() % 4);
    CapturePolicy config;
    auto& filter = config.filter;
    if (coin(random)) {
      filter.node = random.next() % 32;
    }
    if (coin(random)) {
      filter.operation = random.next() % 32;
    }
    if (coin(random)) {
      filter.minimum = static_cast<Quality>(random.next() % 4);
    }
    filter.networks = coin(random) ? random.next() % 32 : 0;
    filter.errors = coin(random);
    filter.deadlocks = coin(random);
    filter.poison = coin(random);
    filter.match_valid = coin(random);
    config.enabled = random.next() % 11;
    config.holdoff = random.next() % 6;
    config.follow = coin(random) ? random.next() % 17 : 0;
    config.freeze_on_wrap = coin(random);
    CaptureAccess access;
    access.clear = !(random.next() % 631);
    access.read = coin(random);
    access.cursor = coin(random);
    access.address = random.next() % 64;
    access.rewind = !(random.next() % 19);
    access.resume = !(random.next() % 11);
    drive(dut, event, config, access);
    bool prior = model.state().wrapped;
    model.advance(event, config, access);
    check::edge(dut);
    compare(dut, model);
    reads += model.state().read.valid;
    faults += model.state().read.valid && (model.state().read.flags & 6);
    wraps += !prior && model.state().wrapped;
  }
  REQUIRE(reads > 10000);
  REQUIRE(faults > 100);
  REQUIRE(wraps > 20);
  std::cout << "Capture ring " << reads << " valid reads " << wraps
            << " buffers wrapped " << faults << " fault samples\n";
  dut.final();
}

} // namespace monitor_check

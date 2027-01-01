// SPDX-License-Identifier: Apache-2.0
#include "wires.h"

#include <VPair.h>
#include <algorithm>

namespace compare {

namespace {

using vortex::SimPlatform;
namespace memory = vortex::b2::hbm;

template <class T>
void insert(T& field, unsigned position, unsigned width, uint32_t value) {
  uint32_t shift = width * position;
  uint32_t mask = ((1u << width) - 1) << shift;
  field = (field & ~mask) | (value << shift);
}

template <class T>
void address(T& data, unsigned p, uint64_t value) {
  if (p == 0) {
    data[0] = value;
    data[1] = (data[1] & 0xffff0000u) | (value >> 32);
  } else {
    data[1] = (data[1] & 0xffffu) | (value << 16);
    data[2] = value >> 16;
  }
}

void drive(VPair& dut, const Offer& host, unsigned p) {
  insert(dut.s_awvalid, p, 1, host.write.has_value());
  insert(dut.s_arvalid, p, 1, host.read.has_value());
  insert(dut.s_wvalid, p, 1, host.data.has_value());
  insert(dut.s_bready, p, 1, host.accept_write);
  insert(dut.s_rready, p, 1, host.accept_read);
  if (host.write) {
    address(dut.s_awaddr, p, host.write->address);
    insert(dut.s_awid, p, 8, host.write->id);
    insert(dut.s_awlen, p, 8, host.write->length);
    insert(dut.s_awsize, p, 3, host.write->size);
    insert(dut.s_awburst, p, 2, host.write->burst);
    insert(dut.s_awlock, p, 1, host.write->locked);
  }
  if (host.read) {
    address(dut.s_araddr, p, host.read->address);
    insert(dut.s_arid, p, 8, host.read->id);
    insert(dut.s_arlen, p, 8, host.read->length);
    insert(dut.s_arsize, p, 3, host.read->size);
    insert(dut.s_arburst, p, 2, host.read->burst);
    insert(dut.s_arlock, p, 1, host.read->locked);
  }
  if (host.data) {
    auto words = &dut.s_wdata[16 * p];
    check::write(words, host.data->data);
    dut.s_wstrb[2 * p] = host.data->strobe;
    dut.s_wstrb[2 * p + 1] = host.data->strobe >> 32;
    insert(dut.s_wlast, p, 1, host.data->last);
  }
}

void output(const VPair& dut, const DrainOutput& port, unsigned p) {
  auto& reply = port.host;
  REQUIRE(bit(dut.s_awready, p) == reply.write_ready);
  REQUIRE(bit(dut.s_wready, p) == reply.data_ready);
  REQUIRE(bit(dut.s_arready, p) == reply.read_ready);
  REQUIRE(bit(dut.s_rvalid, p) == reply.read.has_value());
  REQUIRE(bit(dut.s_bvalid, p) == reply.write.has_value());
  if (reply.write) {
    REQUIRE(uint8_t(dut.s_bid >> (8 * p)) == reply.write->id);
    REQUIRE(((dut.s_bresp >> (2 * p)) & 3u) == unsigned(reply.write->status));
  }
  if (reply.read) {
    REQUIRE(uint8_t(dut.s_rid >> (8 * p)) == reply.read->id);
    REQUIRE(((dut.s_rresp >> (2 * p)) & 3u) == unsigned(reply.read->status));
    REQUIRE(bit(dut.s_rlast, p) == reply.read->last);
    REQUIRE(check::read<Beat>(&dut.s_rdata[16 * p]) == reply.read->data);
  }
  REQUIRE(bit(dut.axi_protocol_fault, p) == port.faults.bridge);
  REQUIRE(bit(dut.window_protocol_fault, p) == port.faults.window);
  REQUIRE(bit(dut.drain_protocol_fault, p) == port.faults.drain);
}

void compare_edge(VPair& dut, const Sample& sample) {
  ++check::cycle;
  management(dut, sample.input.control);
  for (unsigned p = 0; p < 2; ++p) {
    drive(dut, sample.input.ports[p], p);
  }
  pair::physical(dut, sample.native);
  control(dut, sample.output.control);
  REQUIRE(bool(dut.coordinator_fault) == sample.output.control.fault);
  REQUIRE(bool(dut.guard_protocol_fault) == sample.output.guard_fault);
  for (unsigned p = 0; p < 2; ++p) {
    output(dut, sample.output.ports[p], p);
  }
  edge(dut);
}

void memory_run(VPair& dut, uint32_t depth) {
  reset(dut);
  auto& platform = SimPlatform::instance();
  REQUIRE(platform.initialize());
  memory::StackConfig config;
  config.depth = depth;
  config.service.zero_fill = true;
  config.service.pending = 1;
  config.service.column_gap = 3;
  config.faults = {{62, memory::Injection::read_upset, 0, memory::Codeword{1}},
                   {192, memory::Injection::read_upset, 0, memory::Codeword{3}}};
  Stack system("pair", config);
  platform.reset();
  const Observer observer = [&](const Sample& sample) {
    compare_edge(dut, sample);
  };
  Grant low{0, 16384, true, true, true};
  Grant high{16384, aperture, true, true, true};
  Program start;
  start.changes = {{{false, {low, 5}}}, {{true, {high, 42}}}};
  start.pauses = {{0, 40}};
  auto initial = execute(system, start, observer);
  REQUIRE(initial.receipt_stalls > 10);
  REQUIRE(initial.changes[1].status == Decision::installed);

  Program produce;
  PortsArray<memory::Bytes> expected;
  for (unsigned p = 0; p < 2; ++p) {
    auto base = p * 16384u;
    auto& writes = produce.ports[p].writes;
    writes.max_burst = 3;
    Transaction transfer{base + 4005, 521, uint8_t(242 + p), 3, 0};
    for (unsigned i = 0; i < transfer.bytes; ++i) {
      transfer.data.push_back(i + 9 * p);
      transfer.enable.push_back(i % 7 != 0);
      expected[p].push_back(transfer.enable[i] ? transfer.data[i] : 0);
    }
    writes.transfers.push_back(transfer);
    writes.pauses = {{0, 500}};
  }
  auto written = execute(system, produce, observer);
  REQUIRE(written.ports[0].corrected == 1);
  REQUIRE(written.ports[1].writes.response_stalls > 10);
  REQUIRE(!written.ports[0].writes.failed && !written.ports[1].writes.failed);

  Program duplex;
  Grant shared{0, 16384, true, true, false};
  duplex.changes = {{{false, {shared, 99}}, 12}, {{true, {low, 0}}, 12}};
  for (unsigned p = 0; p < 2; ++p) {
    auto base = p * 16384u;
    auto& port = duplex.ports[p];
    port.reads.transfers.push_back({base + 4096, 430, 42});
    port.reads.pauses = {{0, 700}};
    port.writes.transfers.push_back({base, 512, 42, 0, 95, memory::Bytes(512, p + 3)});
  }
  auto active = execute(system, duplex, observer);
  REQUIRE(active.changes[0].status == Decision::installed);
  REQUIRE(active.changes[1].status == Decision::conflict);
  REQUIRE(active.ports[0].drain > 500);
  for (unsigned p = 0; p < 2; ++p) {
    const auto& port = active.ports[p];
    REQUIRE(!port.reads.failed && !port.writes.failed);
    auto& actual = port.reads.records[0].data;
    REQUIRE(std::equal(actual.begin(), actual.end(), expected[p].begin() + 91));
    auto& timing = port.writes.records[0].bursts[0];
    REQUIRE(timing.first_payload > 95 && timing.first_payload < timing.last_payload);
  }

  Program verify;
  for (unsigned p = 0; p < 2; ++p) {
    auto base = p * 16384u;
    auto& port = verify.ports[p];
    port.reads.transfers.push_back({base, 512, 31});
    port.reads.transfers.push_back({base + 4005, 521, 31});
  }
  verify.ports[0].writes.transfers.push_back({0, 70, 8, 0, 0, memory::Bytes(70, 19)});
  verify.ports[0].reads.transfers.push_back({12288, 128, 5});
  verify.ports[1].reads.transfers.push_back({aperture - 1, 1, 255});
  auto seen = execute(system, verify, observer);
  for (unsigned p = 0; p < 2; ++p) {
    auto& records = seen.ports[p].reads.records;
    REQUIRE(records[0].data == memory::Bytes(512, p + 3));
    REQUIRE(records[1].data == expected[p]);
  }
  REQUIRE(seen.ports[0].writes.failed == 1 && seen.ports[0].reads.failed == 1);
  REQUIRE(seen.ports[0].outcomes[unsigned(Outcome::permission)] == 1);
  REQUIRE(seen.ports[0].outcomes[unsigned(Outcome::media)] == 1);
  REQUIRE(seen.ports[1].reads.records[2].data == memory::Bytes{0});

  Program share;
  share.changes = {{{true, {shared, 9}}}};
  auto overlapping = execute(system, share, observer);
  REQUIRE(overlapping.changes[0].status == Decision::installed);
  Program parallel;
  for (auto& port : parallel.ports) {
    port.reads.transfers.push_back({0, 512, 1});
  }
  auto readers = execute(system, parallel, observer);
  for (auto& port : readers.ports) {
    REQUIRE(!port.reads.failed);
    REQUIRE(port.reads.records[0].data == memory::Bytes(512, 3));
  }
  const auto& guard = system.controller().view().memory().guard();
  REQUIRE(guard.client_stats(0).dependencies + guard.client_stats(1).dependencies > 0);
  REQUIRE(!system.pending_data() && platform.idle());
  REQUIRE(!system.controller().view().coordinator().fault());
  std::cout << "Dual-port live AXI depth " << depth << ", " << platform.cycles()
            << " edges, drain " << active.ports[0].drain << " cycles\n";
  platform.finalize();
}

} // namespace

void system() {
  VPair dut;
  memory_run(dut, 1);
  memory_run(dut, 3);
  dut.final();
}

} // namespace compare

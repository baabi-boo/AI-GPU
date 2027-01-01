// SPDX-License-Identifier: Apache-2.0
#include "vectors.h"
#include "tmem/conflicts.h"
#include "tmem/forward.h"
#include "tmem/routes.h"

#include <VTForward.h>
#include <VTRead.h>
#include <VTReadDelay.h>
#include <VTReadSelect.h>
#include <VTWrite.h>
#include <VTWriteSelect.h>

namespace {

using namespace vortex::b2::tmem;

template <class Top>
void drive(Top& dut, const Transfer& input, uint32_t ready) {
  pins::Coordinates address(input.target);
  dut.req_valid = input.valid;
  pins::send<5>(dut.req_bank_id, address.banks);
  pins::send<10>(dut.req_word_addr, address.words);
  pins::send<64>(dut.req_wr_data, input.data);
  pins::send<8>(dut.req_wr_be, input.enable);
  dut.req_half_sel = address.upper;
  dut.bank_ready_mask = ready;
}

template <class Top>
void verify(const Top& dut, const Selection& select) {
  const auto& grant = select.granted;
  pins::Coordinates address(grant.target);
  REQUIRE(dut.req_ready == (select.ready ? 255 : 0));
  REQUIRE(dut.grant_valid == grant.valid);
  REQUIRE(dut.grant_lane_idx_valid == grant.valid);
  pins::compare<5>(dut.grant_bank_id, address.banks);
  pins::compare<10>(dut.grant_word_addr, address.words);
  pins::compare<64>(dut.grant_wr_data, grant.data);
  pins::compare<8>(dut.grant_wr_be, grant.enable);
  REQUIRE(dut.grant_half_sel == address.upper);
  REQUIRE(dut.conflict_ways_out == select.ways);
  REQUIRE(bool(dut.conflict_detected_out) == select.conflict());
  REQUIRE(bool(dut.serializer_busy_out) == !select.ready);
  REQUIRE(dut.conflict_cycles_count == select.conflict_cycles);
}

template <class Top>
void conflicts(Direction direction) {
  Top dut;
  check::reset(dut);
  ConflictQueue model(direction);
  check::Random rng(339086);
  Transfer input;
  size_t combined = 0;
  size_t busy = 0;
  bool generate = true;
  for (unsigned i = 0; i < 45000; ++i) {
    if (generate) {
      input = pins::transfer(rng, i);
    }
    uint32_t ready = i % 5 ? rng.next() : UINT32_MAX;
    drive(dut, input, ready);
    dut.reset = i % 911 == 36;
    dut.eval();
    auto before = model.observe(input, ready);
    verify(dut, before);
    generate = before.ready || dut.reset;
    combined += before.combined != 0;
    busy += !before.ready;
    check::edge(dut);
    if (dut.reset) {
      model.reset();
    } else {
      model.advance(input, ready);
    }
    verify(dut, model.observe(input, ready));
    ++check::cycle;
  }
  REQUIRE(combined > 500);
  REQUIRE(busy > 10000);
  dut.final();
}

template <class Top>
void reads(unsigned latency) {
  Top dut;
  check::reset(dut);
  ReadCrossbar model(latency);
  check::Random rng(991123);
  for (unsigned i = 0; i < 18000; ++i) {
    auto input = pins::transfer(rng, i);
    pins::Coordinates address(input.target);
    BankReplies replies;
    replies.valid = rng.next();
    replies.corrected = rng.next();
    replies.failed = rng.next();
    for (auto& word : replies.data) {
      word = pins::bits(rng);
    }
    dut.lane_req_valid = input.valid;
    pins::send<5>(dut.lane_req_bank_id, address.banks);
    pins::send<10>(dut.lane_req_word_addr, address.words);
    dut.bank_rsp_valid = replies.valid;
    pins::send<64>(dut.bank_rsp_data, replies.data);
    dut.bank_rsp_ecc_ce = replies.corrected;
    dut.bank_rsp_ecc_ue = replies.failed;
    dut.reset = i % 479 == 27;
    dut.eval();
    auto outputs = [&] {
      auto requests = route_reads(input);
      auto received = model.resolve(replies).lanes;
      REQUIRE(dut.bank_rd_valid == requests.banks.valid);
      pins::compare<10>(dut.bank_rd_addr, requests.banks.addresses);
      REQUIRE(dut.lane_rsp_valid == received.valid);
      pins::compare<64>(dut.lane_rsp_data, received.data);
      REQUIRE(dut.lane_rsp_ecc_ce == received.corrected);
      REQUIRE(dut.lane_rsp_ecc_ue == received.failed);
      REQUIRE(dut.coalesced_reads_this_cycle == requests.saved());
      REQUIRE(dut.total_coalesced_reads == model.activity().coalesced);
      REQUIRE(dut.total_bank_reads_issued == model.activity().issued);
    };
    outputs();
    check::edge(dut);
    if (dut.reset) {
      model.reset();
    } else {
      model.advance(input, replies);
    }
    outputs();
    ++check::cycle;
  }
  dut.final();
}

void writes() {
  VTWrite dut;
  check::reset(dut);
  WriteCrossbar model;
  check::Random rng(972165);
  for (unsigned i = 0; i < 18000; ++i) {
    auto input = pins::transfer(rng, i);
    pins::Coordinates address(input.target);
    uint32_t ready = i % 5 ? rng.next() : UINT32_MAX;
    dut.lane_wr_valid = input.valid;
    pins::send<5>(dut.lane_wr_bank_id, address.banks);
    pins::send<10>(dut.lane_wr_word_addr, address.words);
    pins::send<64>(dut.lane_wr_data, input.data);
    pins::send<8>(dut.lane_wr_be, input.enable);
    dut.bank_wr_ready = ready;
    dut.reset = i % 503 == 132;
    dut.eval();
    auto route = route_writes(input, ready);
    REQUIRE(dut.bank_wr_valid == route.banks.targets.valid);
    pins::compare<10>(dut.bank_wr_addr, route.banks.targets.addresses);
    pins::compare<64>(dut.bank_wr_data, route.banks.data);
    pins::compare<8>(dut.bank_wr_be, route.banks.enable);
    REQUIRE(dut.lane_wr_accepted == route.accepted);
    REQUIRE(dut.lane_wr_rejected == route.rejected);
    REQUIRE(dut.bank_be_merged_mask == route.merged);
    check::edge(dut);
    if (dut.reset) {
      model.reset();
    } else {
      model.advance(input, ready);
    }
    REQUIRE(dut.total_bank_writes_issued == model.activity().issued);
    REQUIRE(dut.total_merged_writes == model.activity().merged);
    ++check::cycle;
  }
  dut.final();
}

void sources(VTForward& dut, const ForwardRequest& input, const Returns& a, const Returns& b) {
  pins::Coordinates first(input.a.target);
  pins::Coordinates second(input.b.target);
  dut.rd_a_req_valid = input.a.valid;
  pins::send<5>(dut.rd_a_req_bank_id, first.banks);
  pins::send<10>(dut.rd_a_req_word_addr, first.words);
  dut.rd_b_req_valid = input.b.valid;
  pins::send<5>(dut.rd_b_req_bank_id, second.banks);
  pins::send<10>(dut.rd_b_req_word_addr, second.words);
  dut.bank_wr_valid = input.writes.targets.valid;
  pins::send<10>(dut.bank_wr_addr, input.writes.targets.addresses);
  pins::send<64>(dut.bank_wr_data, input.writes.data);
  pins::send<8>(dut.bank_wr_be, input.writes.enable);
  dut.bank_rmw_active = input.merging.active.valid;
  pins::send<10>(dut.bank_rmw_addr, input.merging.active.addresses);
  pins::send<64>(dut.bank_rmw_merged_data, input.merging.data);
  dut.bank_rmw_commit_valid = input.merging.committing;
  dut.sram_rd_a_rsp_valid = a.valid;
  pins::send<64>(dut.sram_rd_a_rsp_data, a.data);
  dut.sram_rd_a_ecc_ce = a.corrected;
  dut.sram_rd_a_ecc_ue = a.failed;
  dut.sram_rd_b_rsp_valid = b.valid;
  pins::send<64>(dut.sram_rd_b_rsp_data, b.data);
  dut.sram_rd_b_ecc_ce = b.corrected;
  dut.sram_rd_b_ecc_ue = b.failed;
}

void outputs(const VTForward& dut, const BothPorts& result, uint32_t hits) {
  REQUIRE(dut.final_rd_a_rsp_valid == result.a.lanes.valid);
  pins::compare<64>(dut.final_rd_a_rsp_data, result.a.lanes.data);
  REQUIRE(dut.final_rd_a_ecc_ce == result.a.lanes.corrected);
  REQUIRE(dut.final_rd_a_ecc_ue == result.a.lanes.failed);
  REQUIRE(dut.final_rd_b_rsp_valid == result.b.lanes.valid);
  pins::compare<64>(dut.final_rd_b_rsp_data, result.b.lanes.data);
  REQUIRE(dut.final_rd_b_ecc_ce == result.b.lanes.corrected);
  REQUIRE(dut.final_rd_b_ecc_ue == result.b.lanes.failed);
  REQUIRE(dut.rd_a_bypass_hit == result.a.hits);
  REQUIRE(dut.rd_b_bypass_hit == result.b.hits);
  REQUIRE(dut.total_bypass_hits_out == hits);
}

void forwarding() {
  VTForward dut;
  check::reset(dut);
  Forwarder model;
  check::Random rng(951298);
  size_t hits = 0;
  for (unsigned i = 0; i < 27000; ++i) {
    ForwardRequest input;
    input.a = pins::transfer(rng, i);
    input.b = pins::transfer(rng, i + 2);
    input.writes.targets.valid = rng.next();
    input.merging.active.valid = rng.next();
    input.merging.committing = rng.next();
    for (size_t bank = 0; bank < kBanks; ++bank) {
      unsigned depth = i % 17 ? 2 : kDepth;
      input.writes.targets.addresses[bank] = rng.next() % depth;
      input.writes.data[bank] = pins::bits(rng);
      input.writes.enable[bank] = i % 4 ? rng.next() : 255;
      input.merging.active.addresses[bank] = rng.next() % depth;
      input.merging.data[bank] = pins::bits(rng);
    }
    auto a = pins::returns(rng);
    auto b = pins::returns(rng);
    sources(dut, input, a, b);
    dut.reset = i % 521 == 45;
    dut.eval();
    auto before = model.observe(a, b, input.merging);
    outputs(dut, before, model.activity().hits);
    hits += (before.a.hits | before.b.hits) != 0;
    check::edge(dut);
    if (dut.reset) {
      model.reset();
    } else {
      model.advance(input, a, b);
    }
    outputs(dut, model.observe(a, b, input.merging), model.activity().hits);
    ++check::cycle;
  }
  REQUIRE(hits > 4000);
  dut.final();
}

} // namespace

int main() {
  return check::run("Tensor memory routing differential", [] {
    conflicts<VTReadSelect>(Direction::Read);
    conflicts<VTWriteSelect>(Direction::Write);
    reads<VTRead>(1);
    reads<VTReadDelay>(3);
    writes();
    forwarding();
    std::cout << "Routing edges: " << check::cycle << "\n";
  });
}

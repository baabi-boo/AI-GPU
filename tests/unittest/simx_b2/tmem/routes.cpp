// SPDX-License-Identifier: Apache-2.0
#include "vectors.h"
#include "tmem/conflicts.h"
#include "tmem/forward.h"
#include "tmem/routes.h"

#include <bitset>

namespace {

using namespace vortex::b2::tmem;

void halves() {
  Cells cells{};
  CellData data{};
  ByteMasks masks{};
  for (size_t lane = 0; lane < kLanes; ++lane) {
    cells[lane] = {127, uint16_t(448 + lane / 2 + 32 * (lane % 2))};
    data[lane] = 0xff000000 + lane;
    masks[lane] = 15;
  }
  for (unsigned mode = 0; mode < 4; ++mode) {
    auto input = write_cells(cells, Swizzle(mode), 255, data, masks);
    auto result = route_writes(input, UINT32_MAX);
    REQUIRE(result.accepted == 255);
    REQUIRE(result.merged == result.full);
    REQUIRE(result.full == result.banks.targets.valid);
    REQUIRE(std::bitset<32>(result.merged).count() == 4);
    ReadCrossbar crossbar;
    auto read = read_cells(cells, Swizzle(mode), 255);
    auto selected = crossbar.advance(read, {}).request;
    REQUIRE(selected.followers == 170);
    REQUIRE(selected.banks.valid == result.merged);
    REQUIRE(selected.banks.addresses == result.banks.targets.addresses);
    BankReplies replies;
    replies.valid = result.merged;
    replies.data = result.banks.data;
    auto pair = 1u << input.target[0].bank;
    replies.corrected = pair;
    REQUIRE(crossbar.resolve(replies).lanes.corrected == 3);
    auto response = crossbar.resolve(replies).lanes;
    REQUIRE(collect_cells(read, response) == data);
    replies.failed = pair;
    auto partial = crossbar.advance({}, replies).response;
    auto extracted = collect_cells(read, partial.lanes);
    REQUIRE(extracted[0] == 0 && extracted[1] == 0 && extracted[2] == data[2]);
    REQUIRE(crossbar.activity().delivered == 8);
    REQUIRE(crossbar.activity().issued == 4);
    REQUIRE(crossbar.activity().coalesced == 4);
    REQUIRE(!crossbar.busy());
    check::rejects([&] { collect_cells({}, response); });
  }
  masks[7] = 16;
  check::rejects([&] { write_cells(cells, Swizzle::Linear, 255, data, masks); });
  cells[7].column = 512;
  REQUIRE(write_cells(cells, Swizzle::Linear, 127, data, masks).valid == 127);
}

void serialize(Direction direction) {
  ConflictQueue queue(direction);
  check::Random rng(38174);
  uint64_t total = 0;
  for (unsigned batch = 0; batch < 3000; ++batch) {
    auto input = pins::transfer(rng, batch);
    total += std::bitset<8>(input.valid).count();
    uint8_t issued = 0;
    for (unsigned i = 0; i < 11; ++i) {
      uint32_t available = i < 3 ? rng.next() : UINT32_MAX;
      auto select = queue.advance(i == 0 ? input : Transfer{}, available);
      REQUIRE(select.ready == (i == 0));
      const auto& granted = select.granted;
      REQUIRE(!(issued & granted.valid));
      REQUIRE(!(granted.valid & select.deferred));
      REQUIRE((issued | granted.valid | select.deferred) == input.valid);
      REQUIRE(!(granted.footprint().banks & ~available));
      REQUIRE(!(select.unavailable & ~select.deferred));
      REQUIRE(granted.target == input.target);
      REQUIRE(granted.data == input.data);
      REQUIRE(granted.enable == input.enable);
      if (direction == Direction::Write) {
        auto writes = route_writes(granted, available);
        REQUIRE(!writes.rejected);
        REQUIRE(writes.accepted == granted.valid);
      } else {
        auto reads = route_reads(granted);
        REQUIRE(!reads.conflicting);
        REQUIRE(reads.saved() == std::bitset<8>(select.combined).count());
      }
      issued |= granted.valid;
      if (!select.deferred) {
        break;
      }
    }
    REQUIRE(issued == input.valid);
    REQUIRE(queue.ready());
  }
  REQUIRE(queue.activity().granted == total);
  REQUIRE(queue.activity().serialized > 0);
  REQUIRE(queue.activity().stalled > 0);
  REQUIRE(queue.activity().combined > 0);
  queue.reset();
  REQUIRE(queue.priority() == 0);
  REQUIRE(queue.activity().accepted == 0);
}

void collisions() {
  Transfer transfer;
  transfer.valid = 255;
  transfer.enable = {1, 2, 2, 4, 8, 0, 16, 3};
  transfer.data.fill(UINT64_MAX);
  transfer.target[3].word = 1;
  transfer.target[7].word = 1;
  transfer.target[6].bank = 31;
  WriteCrossbar xbar;
  auto route = xbar.advance(transfer, 1);
  REQUIRE(route.contributors[0] == 19);
  REQUIRE(route.accepted == 51);
  REQUIRE(route.blocked == 64);
  REQUIRE(route.overlapping == 132);
  REQUIRE(route.mismatched == 136);
  REQUIRE(route.rejected == (255 ^ 51));
  REQUIRE(route.banks.enable[0] == 11);
  REQUIRE(route.banks.data[0] == 0xff00ffff);
  REQUIRE(xbar.activity().merged == 1);
  REQUIRE(xbar.activity().partial == 1);
  REQUIRE(xbar.activity().bytes == 3);
  xbar.reset();
  REQUIRE(xbar.activity().issued == 0);
  ReadCrossbar reads(3);
  REQUIRE(reads.advance(transfer, {}).request.conflicting == 136);
  REQUIRE(reads.busy());
  for (size_t i = 0; i < 2; ++i) {
    REQUIRE(reads.advance({}, {}).response.missing == 0);
  }
  BankReplies replies;
  replies.valid = 1;
  REQUIRE(reads.advance({}, replies).response.missing == 64);
  REQUIRE(reads.activity().missing == 1);
  REQUIRE(reads.activity().delivered == 7);
  REQUIRE(!reads.busy());
  check::rejects([] { ReadCrossbar invalid(0); });
  check::rejects([] { ReadCrossbar invalid(4097); });
  check::rejects([] { ConflictQueue invalid(Direction(2)); });
  transfer.target[6].bank = 32;
  check::rejects<std::out_of_range>([&] { reads.advance(transfer, {}); });
  REQUIRE(!reads.busy());
}

void priorities() {
  Transfer request;
  request.valid = 255;
  for (size_t i = 0; i < kLanes; ++i) {
    request.target[i].word = i;
  }
  ConflictQueue queue(Direction::Read);
  for (unsigned batch = 0; batch < 16; ++batch) {
    REQUIRE(queue.priority() == (2 * batch) % 8);
    for (unsigned step = 0; step < 8; ++step) {
      auto pick = queue.advance(request, 1);
      REQUIRE(pick.granted.valid == (1u << ((2 * batch + step) % 8)));
      REQUIRE(pick.ways == 8 - step);
      REQUIRE(pick.ready == !step);
    }
  }
  REQUIRE(queue.observe({}, 1).conflict_cycles == 16 * 7);
  REQUIRE(queue.activity().peak_demand[8] == 16);
}

void overlays() {
  Forwarder port;
  ForwardRequest first;
  first.writes.targets.valid = 1;
  first.writes.data[0] = 0x11223344;
  first.writes.enable[0] = 255;
  port.advance(first, {}, {});
  ForwardRequest second;
  second.a.valid = 1;
  second.b.valid = 3;
  second.b.target[1].word = 7;
  second.writes.targets.valid = 1;
  second.writes.data[0] = 0x55667788;
  second.writes.enable[0] = 5;
  port.advance(second, {}, {});
  Returns raw;
  raw.valid = 3;
  raw.failed = 3;
  raw.data.fill(0x9999);
  auto result = port.observe(raw, raw, {});
  REQUIRE(result.a.lanes.data[0] == 0x11663388);
  REQUIRE(result.a.lanes.failed == 3);
  REQUIRE(result.a.lanes.data[1] == 0x9999);
  REQUIRE(result.b.hits == 1);
  second.merging.active.valid = 1;
  second.merging.data[0] = 0x12345678;
  port.advance(second, raw, raw);
  auto merged = port.observe(raw, raw, {});
  REQUIRE(merged.a.lanes.data[0] == 0x12665688);
  REQUIRE(merged.a.lanes.failed == 2);
  REQUIRE(merged.a.replaced == 1);
  MergePorts pending;
  pending.committing = 1;
  pending.data[0] = 0x76543210;
  auto last = port.observe(raw, raw, pending);
  REQUIRE(last.a.lanes.data[0] == 0x76543210);
  REQUIRE(last.b.lanes.data[0] == 0x76543210);
  REQUIRE(last.b.lanes.data[1] == 0x9999);
  REQUIRE(last.b.lanes.failed == 2);
  REQUIRE(last.b.from_merge == 1);
  REQUIRE(port.activity().hits == 2);
  pending.active.addresses[0] = 1024;
  check::rejects<std::out_of_range>([&] { port.observe(raw, raw, pending); });
  port.reset();
  REQUIRE(port.observe(raw, raw, {}).a.hits == 0);
}

} // namespace

int main() {
  return check::run("Tensor memory routes", [] {
    halves();
    serialize(Direction::Read);
    serialize(Direction::Write);
    collisions();
    priorities();
    overlays();
  });
}

// SPDX-License-Identifier: Apache-2.0
#include "axi/program.h"
#include "axi/trace.h"
#include "check.h"

#include <algorithm>
#include <sstream>

namespace {

using namespace vortex::b2::axi;
using vortex::SimPlatform;
using vortex::b2::hbm::Bytes;
using vortex::b2::hbm::StackConfig;
using check::rejects;

void headers() {
  for (unsigned length = 0; length < 256; ++length) {
    const auto len = static_cast<uint8_t>(length);
    uint64_t bytes = 64 * (length + 1);
    for (uint32_t offset = 0; offset < 4096; offset += 64) {
      Header start{offset, 19, len};
      REQUIRE(start.beats() == length + 1);
      REQUIRE(start.status() == (offset + bytes <= 4096 ? Response::okay : Response::slave));
      start.address += aperture - 4096;
      Response expected = length >= 64 ? Response::slave
                        : offset + bytes <= 4096 ? Response::okay : Response::decode;
      REQUIRE(start.status() == expected);
      start.address = aperture;
      REQUIRE(start.status() == Response::decode);
      start.address++;
      REQUIRE(start.status() == Response::slave);
      start.address--;
      start.locked = true;
      REQUIRE(start.status() == Response::slave);
    }
  }
  for (uint8_t size = 0; size < 8; ++size) {
    for (uint8_t burst = 0; burst < 4; ++burst) {
      Header value{64, 1, 0, size, burst};
      bool accepted = size == 6 && burst == 1;
      REQUIRE(value.status() == (accepted ? Response::okay : Response::slave));
    }
  }
  for (auto header : {Header{uint64_t{1} << 48}, Header{0, 0, 0, 8}, Header{0, 0, 0, 6, 4}}) {
    rejects<std::out_of_range>([&] { header.status(); });
  }
}

void splits() {
  check::Random random(322);
  for (uint32_t limit = 1; limit <= 64; ++limit) {
    for (unsigned trial = 0; trial < 80; ++trial) {
      uint64_t address = random.next() % 8192;
      uint64_t length = 1 + random.next() % 21000;
      Partition plan(address, length, limit);
      uint64_t count = 0;
      for (size_t i = 0; i < plan.size(); ++i) {
        auto part = plan.segment(i, 22);
        auto& header = part.header;
        REQUIRE(header.id == 22 && header.status() == Response::okay);
        REQUIRE(part.first == count);
        REQUIRE(header.address == 64 * (address / 64 + count));
        REQUIRE(header.beats() <= limit);
        count += header.beats();
        if (i + 1 < plan.size() && header.beats() != limit) {
          REQUIRE((header.address + header.beats() * 64) % 4096 == 0);
        }
      }
      REQUIRE(count == (address % 64 + length + 63) / 64);
    }
  }

  // A full-aperture plan must permit direct access to the final burst.
  Partition large(1, aperture - 1, 1);
  REQUIRE(large.size() == (1u << 25));
  REQUIRE(large.segment(large.size() - 1, 1).header.address == aperture - 64);
  rejects<std::out_of_range>([&] { large.segment(large.size(), 22); });
  rejects([] { Partition(0, 1, 65); });
  rejects([] { Partition(1, 0, 1); });
  rejects<std::out_of_range>([] { Partition(aperture - 1, 2, 1); });

  Partition mixed(4094, 67, 3);
  Bytes source(67);
  Bytes enable(67);
  Bytes result(67);
  for (unsigned i = 0; i < 67; ++i) {
    source[i] = i + 1;
    enable[i] = i % 2 == 0;
  }
  auto first = mixed.payload(0, 0, source, enable);
  REQUIRE(first.last && first.strobe == (uint64_t{1} << 62));
  mixed.unpack(0, 0, first.data, result);
  for (unsigned i = 0; i < 2; ++i) {
    auto part = mixed.payload(1, i, source, enable);
    REQUIRE(part.last == bool(i));
    REQUIRE(part.strobe == (i ? 1 : UINT64_C(0x5555555555555555)));
    mixed.unpack(1, i, part.data, result);
  }
  for (unsigned i = 0; i < source.size(); ++i) {
    REQUIRE(result[i] == (enable[i] ? source[i] : 0));
  }
  rejects<std::out_of_range>([&] { mixed.payload(0, 1, source); });
  rejects<std::out_of_range>([&] { mixed.unpack(1, 2, first.data, result); });
}

void invalid_inputs() {
  Program program;
  auto& first = program.ports[1].writes;
  first.transfers.push_back({0, 2});
  rejects([&] { program.validate(); });
  first.transfers[0].data = {1, 2};
  first.transfers[0].enable = {1, 2};
  rejects([&] { program.validate(); });
  first.transfers[0].enable = {0, 1};
  program.changes.push_back({{false, {{0, 64, true, true, true}, 9}}});
  REQUIRE(program.validate() == 2);
  program.beat_limit = 1;
  rejects<std::length_error>([&] { program.validate(); });
  program.beat_limit = 10;
  program.deadline = 3;
  first.transfers[0].payload_release = 3;
  rejects([&] { program.validate(); });
  first.transfers[0].payload_release = 0;
  first.pauses = {{0, 3}, {2, 3}};
  rejects([&] { program.validate(); });
  first.pauses.clear();
  first.max_burst = 0;
  rejects([&] { program.validate(); });
  auto bad = StackConfig{};
  bad.geometry.channels = 1;
  rejects([&] { Pair{vortex::b2::hbm::Layout(bad.geometry)}; });

  Pair pair;
  Input input;
  input.ports[1].read = Header{0, 0, 0, 6, 4};
  rejects<std::out_of_range>([&] { pair.advance(input, std::vector<vortex::b2::hbm::Feedback>(2)); });
  REQUIRE(pair.memory().guard().stats().cycles == 0);
  Drain port;
  DrainInput lower;
  lower.result = Result{Kind::read, 256};
  rejects<std::out_of_range>([&] { port.advance(lower); });
  Window filter;
  WindowInput window;
  window.access = Access{Kind::read, aperture / width};
  rejects<std::out_of_range>([&] { filter.advance(window); });
  REQUIRE(filter.idle());
  Coordinator management;
  PortsArray<Peer> peers{};
  peers[0].response.status = Decision::conflict;
  rejects<std::out_of_range>([&] { management.advance({}, peers); });
  REQUIRE(management.ready());
  std::ostringstream output;
  Trace recorder(output);
  Sample sample;
  recorder(sample);
  rejects([&] { recorder(sample); });
  output.setstate(std::ios::badbit);
  rejects<std::runtime_error>([&] { Trace trace(output); });
}

void window_failures() {
  auto& platform = SimPlatform::instance();
  REQUIRE(platform.initialize());
  StackConfig config;
  config.depth = 1;
  config.service.zero_fill = true;
  Stack system("window", config);
  platform.reset();

  Program grant;
  grant.changes = {{{false, {{64, 256, true, false, true}, 0}}}};
  REQUIRE(execute(system, grant).changes[0].status == Decision::installed);
  Program write;
  auto& writes = write.ports[0].writes.transfers;
  writes.push_back({68, 320, 7, 1, 10, Bytes(320, 254)});
  writes.push_back({0, 100, 8, 9, 2, Bytes(100, 1), Bytes(100, 0)});
  auto attempts = execute(system, write);
  auto& one = attempts.ports[0];
  REQUIRE(one.writes.failed == 1);
  REQUIRE(one.writes.records[0].bursts[0].statuses[0] == Response::slave);
  REQUIRE(one.writes.records[1].bursts[0].statuses[0] == Response::okay);
  REQUIRE(one.outcomes[unsigned(Outcome::outside)] == 1);
  REQUIRE(one.outcomes[unsigned(Outcome::okay)] == 3);
  REQUIRE(system.controller().view().memory().guard().stats().masked_merges == 1);

  Program change;
  Grant both{64, 256, true, true, false};
  change.changes = {{{true, {both, 2}}}, {{false, {both, 2}}}, {{true, {both, 3}}}};
  auto permissions = execute(system, change);
  REQUIRE(permissions.changes[0].status == Decision::conflict);
  REQUIRE(permissions.changes[1].status == Decision::installed);
  REQUIRE(permissions.changes[2].status == Decision::installed);

  Program read;
  for (auto& port : read.ports) {
    port.reads.transfers.push_back({0, 320});
  }
  auto reports = execute(system, read);
  for (auto& report : reports.ports) {
    REQUIRE(report.reads.failed == 2);
    auto& result = report.reads.records[0];
    REQUIRE(result.bursts.size() == 1);
    REQUIRE(result.bursts[0].statuses.front() == Response::slave);
    REQUIRE(result.bursts[0].statuses.back() == Response::slave);
    for (unsigned i = 0; i < 320; ++i) {
      REQUIRE(result.data[i] == (i >= 68 && i < 256 ? 254 : 0));
    }
  }

  Program denied;
  denied.changes = {{{false, {{1, 2, true, false, false}, 5}}}, {{true, {{}, 8}}}};
  auto off = execute(system, denied);
  REQUIRE(off.changes[0].status == Decision::geometry);
  REQUIRE(off.changes[1].status == Decision::revoked);
  REQUIRE(!system.controller().view().coordinator().grant(0).enable);
  platform.reset();
  REQUIRE(!system.controller().pending_data());
  REQUIRE(execute(system, grant).changes[0].status == Decision::installed);
  REQUIRE(execute(system, change).changes[2].status == Decision::installed);
  auto again = execute(system, read);
  REQUIRE(again.ports[0].reads.records[0].data == reports.ports[0].reads.records[0].data);
  platform.finalize();
}

void timeout() {
  auto& platform = SimPlatform::instance();
  REQUIRE(platform.initialize());
  Stack stack("closed", StackConfig{});
  platform.reset();
  Program denied;
  denied.ports[1].reads.transfers.push_back({0, 8});
  denied.deadline = 12;
  rejects<std::runtime_error>([&] { execute(stack, denied); });
  REQUIRE(!platform.idle() && platform.cycles() == 12);
  rejects<std::logic_error>([&] { execute(stack, denied); });
  platform.finalize();
}

void run() {
  headers();
  splits();
  invalid_inputs();
  window_failures();
  timeout();
}

} // namespace

int main() {
  return check::run("AXI native", run);
}

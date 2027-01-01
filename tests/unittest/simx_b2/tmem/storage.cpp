// SPDX-License-Identifier: Apache-2.0
#include "pins.h"
#include "session.h"
#include "tmem/checked.h"

#include <vector>

namespace {

using namespace vortex::b2::tmem;

void codewords() {
  REQUIRE(parity(0) == 0);
  REQUIRE(parity(1) == 7);
  REQUIRE(parity(2) == 11);
  REQUIRE(parity(1ULL << 63) == 0x67);
  check::rejects<std::out_of_range>([] { Word::bit(kCodeBits); });
  check::Random random(401);
  IntegrityReport report;
  for (unsigned trial = 0; trial < 32; ++trial) {
    uint64_t data = trial ? pins::bits(random) : 0;
    auto clean = encode(data);
    REQUIRE(clean.valid && !clean.injected);
    REQUIRE(clean.word.data == data);
    REQUIRE(decode(clean.word).status == Integrity::Clean);
    report.sample(decode(clean.word));
    for (size_t first = 0; first < kCodeBits; ++first) {
      Injection injection{true, Word::bit(first)};
      auto injected = encode(data, injection);
      REQUIRE(injected.valid && injected.injected);
      auto fixed = decode(injected.word);
      REQUIRE(fixed.valid && fixed.corrected());
      REQUIRE(fixed.word == clean.word);
      REQUIRE(fixed.index == first);
      REQUIRE(fixed.parity_only() == (first >= 64));
      REQUIRE(fixed.syndrome != 0);
      report.sample(fixed);
      auto bubble = decode(injected.word, false);
      REQUIRE(!bubble.valid && !bubble.corrected() && !bubble.uncorrectable());
      REQUIRE(bubble.word == injected.word);
      REQUIRE(bubble.syndrome == fixed.syndrome);
      report.sample(bubble);
      for (size_t second = first + 1; second < kCodeBits; ++second) {
        auto bad = injected.word ^ Word::bit(second);
        auto result = decode(bad);
        REQUIRE(result.valid && result.uncorrectable());
        REQUIRE(!result.corrected() && !result.parity_only());
        REQUIRE(result.syndrome != 0);
        REQUIRE(result.word == bad);
        report.sample(result);
      }
    }
  }
  REQUIRE(report.fixed_data == 32 * 64);
  REQUIRE(report.fixed_parity == 32 * 8);
  REQUIRE(report.failed == 32 * 2556);
  REQUIRE(report.examined == 32 * (1 + 72 + 2556));
  for (auto count : report.bits) {
    REQUIRE(count == 32);
  }
  auto odd_unused = decode({0, 0x7f});
  REQUIRE(odd_unused.uncorrectable());
  REQUIRE(odd_unused.syndrome == 0x7f);
}

void masks() {
  Bank bank;
  const uint64_t old_data = 0x8899aabbccddeeffULL;
  const uint64_t new_data = 0x7766554433221100ULL;
  for (unsigned mask = 0; mask < 256; ++mask) {
    BankRequest request;
    uint16_t address = 1023 - mask;
    request.a = {true, address};
    request.b = {true, address};
    request.write = {true, address, old_data, 255, {true, Word::bit(mask % kCodeBits)}};
    REQUIRE(bank.advance(request).commit.source == Source::Full);
    request.write = {true, address, new_data, uint8_t(mask)};
    auto initial = bank.advance(request);
    REQUIRE(initial.a.word.data == old_data);
    REQUIRE(initial.b.word.data == old_data);
    REQUIRE(initial.a.corrected() && initial.b.corrected());
    REQUIRE(initial.write_ready);
    REQUIRE((initial.commit.source == Source::Full) == (mask == 255));
    bool partial = mask != 255 && mask != 0;
    request.write.valid = partial;
    request.write.data = 0;
    request.write.enable = 255;
    auto sampled = bank.advance(request);
    REQUIRE(sampled.a.word.data == (mask == 255 ? new_data : old_data));
    REQUIRE(sampled.merge_active == partial);
    REQUIRE(sampled.write_ready != partial);
    REQUIRE((sampled.commit.source == Source::Merge) == partial);
    uint64_t expected = 0;
    for (unsigned byte = 0; byte < 8; ++byte) {
      uint64_t selected = mask & (1u << byte) ? new_data : old_data;
      expected |= selected & (uint64_t(0xff) << (8 * byte));
    }
    auto retired = bank.advance({});
    REQUIRE(retired.a.valid && retired.b.valid);
    REQUIRE(retired.a.word.data == expected);
    REQUIRE(retired.b.word.data == expected);
    REQUIRE(retired.a.corrected() == !mask);
    REQUIRE(!bank.pending());
    if (mask) {
      REQUIRE(bank.raw(address) == encode(expected).word);
    }
  }
  auto& stats = bank.activity();
  REQUIRE(stats.reads == 6 * 256);
  REQUIRE(stats.reads_checked.examined == stats.reads);
  REQUIRE(stats.bypassed == 2 * (256 + 255));
  REQUIRE(stats.complete_writes == 257);
  REQUIRE(stats.partial_writes == 254);
  REQUIRE(stats.merge_checked.examined == 254);
  REQUIRE(stats.merge_checked.fixed_data + stats.merge_checked.fixed_parity == 254);
  REQUIRE(stats.write_stalls == 254);
  REQUIRE(stats.injections == 256);
  REQUIRE(stats.empty_writes == 1);
  REQUIRE(bank.observe({}).merges == 254);
}

void scrub() {
  Bank bank;
  BankRequest request;
  request.write = {true, 3, 57, 255, {true, Word::bit(69)}};
  request.scrub = {true, 3};
  REQUIRE(!bank.advance(request).scrub_ready);
  request.write.valid = false;
  request.b = {true, 3};
  REQUIRE(!bank.advance(request).scrub_ready);
  request.a = request.b;
  request.b.valid = false;
  REQUIRE(bank.advance(request).scrub_ready);
  auto response = bank.advance(request);
  REQUIRE(response.scrub_valid && response.auxiliary.parity_only());
  REQUIRE(response.a.corrected());
  REQUIRE(!response.scrub_ready);
  REQUIRE(bank.repairing());
  request.powered = false;
  REQUIRE(!bank.advance(request).repairing());
  REQUIRE(bank.repairing());
  request.powered = true;
  request.write = {true, 9, 12};
  REQUIRE(bank.advance(request).commit.source == Source::Full);
  REQUIRE(bank.repairing());
  request.write.enable = 0;
  REQUIRE(bank.advance(request).repairing());
  REQUIRE(!bank.repairing());
  REQUIRE(bank.raw(3) == encode(57).word);
  REQUIRE(bank.raw(9) == encode(12).word);
  REQUIRE(bank.activity().scrub_checked.fixed_parity == 1);
  REQUIRE(bank.activity().scrub_writes == 1);
  REQUIRE(bank.activity().scrub_stalls == 6);
  REQUIRE(bank.activity().unpowered == 1);
  for (bool defer : {false, true}) {
    request = {};
    request.write = {true, 5, 19, 255, {true, Word::bit(2)}};
    bank.advance(request);
    request.write.valid = false;
    request.scrub = {true, 5};
    REQUIRE(bank.advance(request).scrub_ready);
    if (defer) {
      REQUIRE(bank.advance({}).auxiliary.corrected());
      REQUIRE(bank.repairing());
    }
    request.write = {true, 5, 91};
    bank.advance(request);
    REQUIRE(!bank.repairing());
    REQUIRE(!bank.pending());
    REQUIRE(bank.raw(5) == encode(91).word);
  }
  REQUIRE(bank.activity().scrub_superseded == 2);
}

void reset_and_power() {
  Bank bank;
  BankRequest request;
  request.write = {true, 10, 21, 3};
  bank.advance(request);
  REQUIRE(bank.pending());
  request.powered = false;
  request.a = {true, 10};
  REQUIRE(bank.advance(request).merge_active);
  REQUIRE(bank.raw(10) == encode(21).word);
  REQUIRE(!bank.advance(request).a.valid);
  request.powered = true;
  request.write.data = 31;
  bank.advance(request);
  bank.advance(request, true);
  REQUIRE(!bank.pending());
  REQUIRE(bank.activity().cycles == 0);
  REQUIRE(!bank.observe({}).a.valid);
  REQUIRE(bank.observe({}).merges == 0);
  REQUIRE(!bank.raw(10).any());
  REQUIRE(!bank.observe({}).merged_data);
  check::rejects<std::out_of_range>([&] { bank.raw(kDepth); });
  request.write.address = kDepth;
  check::rejects<std::out_of_range>([&] { bank.advance(request); });
  REQUIRE(bank.activity().cycles == 0);
  bank.reset();
  REQUIRE(!bank.pending());
}

void preflight() {
  CheckedBank bank;
  Command command{Access::Store, 100, 7, 0, 255, {true, Word::bit(56) ^ Word::bit(57)}};
  REQUIRE(bank.advance(&command, false).accepted);
  REQUIRE(bank.valid() && bank.result().written && bank.result().injected);
  auto damaged = bank.bank().raw(7);
  REQUIRE(damaged.data == 0x0300000000000000ULL);
  command = {Access::Store, 101, 7, 90, 1};
  REQUIRE(!bank.advance(&command, false).accepted);
  REQUIRE(bank.result().tag == 100);
  REQUIRE(bank.advance(&command, true).accepted);
  REQUIRE(!bank.valid());
  REQUIRE(!bank.advance(&command, true).accepted);
  REQUIRE(bank.valid() && bank.result().failed());
  REQUIRE(!bank.result().written);
  REQUIRE(bank.bank().raw(7) == damaged);
  REQUIRE(!bank.bank().activity().merge_checked.examined);
  Command invalid{Access::Load, 0, kDepth};
  check::rejects<std::out_of_range>([&] { bank.advance(&invalid, true); });
  invalid = {Access::Scrub, 0, 0, 0, 1};
  check::rejects([&] { bank.advance(&invalid, true); });
  invalid = {Access(7), 0, 0};
  check::rejects([&] { bank.advance(&invalid, true); });
  REQUIRE(bank.valid() && bank.result().tag == 101);
  command = {Access::Load, 102, 7};
  bank.advance(&command, true);
  bank.advance(nullptr, true);
  REQUIRE(bank.result().failed() && !bank.result().data);
  command = {Access::Store, 103, 7, 12};
  bank.advance(&command, true);
  REQUIRE(bank.result().written && !bank.result().failed());
  REQUIRE(bank.bank().raw(7) == encode(12).word);
  bank.advance(nullptr, true);
  REQUIRE(!bank.busy());
  command.enable = 7;
  bank.advance(&command, true);
  bank.advance(nullptr, true);
  REQUIRE(bank.phase() == CheckedBank::Phase::Merge);
  bank.reset();
  REQUIRE(!bank.busy() && !bank.bank().pending());
  REQUIRE(!bank.bank().raw(7).any());
}

struct Expected {
  Integrity status = Integrity::Clean;
  uint64_t data = 0;
  bool written = false;
  bool injected = false;
};

struct Reference {
  uint64_t data = 0;
  Integrity error = Integrity::Clean;

  Expected apply(const Command& command, Integrity fault) {
    bool store = command.access == Access::Store;
    bool read_old = !store || (command.enable && command.enable != 255);
    Expected result;
    if (read_old) {
      result.status = error;
      if (error == Integrity::Uncorrectable) {
        return result;
      }
    }
    if (store && command.enable) {
      for (unsigned i = 0; i < 8; ++i) {
        if (command.enable & (1u << i)) {
          uint64_t mask = uint64_t(255) << (8 * i);
          data = (command.data & mask) | (data & ~mask);
        }
      }
      error = fault;
      result.injected = error != Integrity::Clean;
      result.written = true;
    } else if (command.access == Access::Scrub && error == Integrity::Corrected) {
      error = Integrity::Clean;
      result.written = true;
    } else if (command.access == Access::Load) {
      result.data = data;
    }
    return result;
  }
};

void streams(unsigned depth) {
  vortex::b2::SimulationSession session;
  auto& platform = vortex::SimPlatform::instance();
  auto stream = CheckedStream::Create("guard", depth);
  platform.reset();
  std::array<Reference, 17> words{};
  std::vector<Command> commands;
  std::vector<Expected> expected;
  check::Random random(34260 + depth);
  for (uint64_t tag = 0; tag < 12000; ++tag) {
    Command command;
    Integrity fault = Integrity::Clean;
    command.tag = tag;
    command.address = random.next() % words.size();
    unsigned type = random.next() % 7;
    if (type < 4) {
      command.access = Access::Store;
      command.data = pins::bits(random);
      command.enable = type < 2 ? 255 : uint8_t(random.next());
      if (random.next() % 2) {
        auto first = random.next() % kCodeBits;
        command.injection = {true, Word::bit(first)};
        fault = Integrity::Corrected;
        if (random.next() % 3 == 0) {
          auto second = (first + 1 + random.next() % 71) % kCodeBits;
          command.injection.mask = command.injection.mask ^ Word::bit(second);
          fault = Integrity::Uncorrectable;
        }
      }
    } else if (type == 4) {
      command.access = Access::Scrub;
    }
    commands.push_back(command);
    expected.push_back(words[command.address].apply(command, fault));
  }
  size_t sent = 0;
  size_t got = 0;
  for (unsigned cycle = 0; cycle < 250000; ++cycle) {
    if (sent < commands.size() && stream->requests.try_send(commands[sent])) {
      ++sent;
    }
    if (cycle % 41 < 16 && !stream->results.empty()) {
      REQUIRE(got < expected.size());
      const auto& reference = expected[got];
      auto response = stream->results.peek();
      REQUIRE(response.tag == got);
      REQUIRE(response.access == commands[got].access);
      REQUIRE(response.status == reference.status);
      REQUIRE(response.data == reference.data);
      REQUIRE(response.written == reference.written);
      REQUIRE(response.injected == reference.injected);
      stream->results.pop();
      ++got;
    }
    if (got == expected.size() && !stream->view().busy() && platform.idle()) {
      break;
    }
    platform.tick();
  }
  REQUIRE(sent == commands.size());
  REQUIRE(got == sent);
  REQUIRE(!stream->view().busy());
  REQUIRE(platform.idle());
  REQUIRE(stream->view().bank().activity().merge_checked.failed == 0);
  for (size_t i = 0; i < words.size(); ++i) {
    auto final = decode(stream->view().bank().raw(i));
    REQUIRE(final.status == words[i].error);
    if (!final.uncorrectable()) {
      REQUIRE(final.word.data == words[i].data);
    }
  }
  platform.reset();
  REQUIRE(!stream->view().bank().activity().cycles);
}

} // namespace

int main() {
  return check::run("Tensor memory storage", [] {
    codewords();
    masks();
    scrub();
    reset_and_power();
    preflight();
    for (auto depth : {1, 2, 8}) {
      streams(depth);
    }
  });
}

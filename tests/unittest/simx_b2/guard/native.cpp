// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "guard/transfer.h"
#include "guard/walker.h"
#include "b2/secded.h"

#include <algorithm>

namespace {

using namespace vortex::b2::hbm;

class Run {
public:
  Run() {
    REQUIRE(vortex::SimPlatform::instance().initialize());
  }

  ~Run() {
    vortex::SimPlatform::instance().finalize();
  }
};

void limits() {
  Geometry config;
  config.channels = 128;
  config.banks = 256;
  config.row_bits = 32;
  config.column_bits = 11;
  config.tag_bits = 32;
  Layout full(config);
  Ownership ownership(full, {64, 64, 32});
  Identity id{(1u << 25) - 1, true, 63};
  REQUIRE(ownership.encode(id) == UINT32_MAX);
  auto returned = ownership.decode(UINT32_MAX);
  REQUIRE(returned.write && returned.slot == id.slot && returned.generation == id.generation);
  REQUIRE(ownership.next(id.generation) == 0);
  check::rejects([&] { Patrol p(ownership); });
  check::rejects([&] { Ownership invalid(full, {65, 8, 1}); });
  check::rejects([&] { Ownership invalid(full, {1, 65, 8}); });
  config.tag_bits = 3;
  check::rejects([&] { Ownership invalid(Layout(config), {1, 4, 8}); });
  Ownership small(Layout(config), {1, 1, 1});
  check::rejects([&] { small.validate(Access{Kind::read, 0, 2}); });
  check::rejects([&] { small.validate(Access{static_cast<Kind>(4)}); });
  check::rejects([&] { small.decode(8); });
  check::rejects<std::out_of_range>([&] { small.encode({1, false, 1}); });
  Guard array(ownership);
  std::vector<Client> clients(64);
  for (uint32_t c = 0; c < 64; ++c) {
    clients[c].access = Access{Kind::read, 55, UINT32_MAX};
  }
  for (uint32_t i = 0; i < 64; ++i) {
    REQUIRE(array.advance(clients, false, nullptr) == i);
  }
  REQUIRE(!array.admission(clients));
  REQUIRE(array.client_stats(63).dependencies == 1);
  REQUIRE(array.stats().peak == 64);
  REQUIRE(array.request()->address == 55);
  array.reset();
  REQUIRE(!array.stats().live && !array.fault() && !array.request());

  Span huge(full, 1, UINT64_MAX);
  REQUIRE(huge.count() == full.beats());
  auto tail = huge.locate(huge.count() - 1);
  REQUIRE(tail.beat == full.beats() - 1 && tail.length == 64);
  REQUIRE(tail.first == 0 && tail.offset == UINT64_MAX - 64);
  check::rejects([&] { Span invalid(full, UINT64_MAX, 2); });
  check::rejects([&] { Span invalid(full, 0, 0); });
  check::rejects<std::out_of_range>([&] { huge.locate(huge.count()); });
  check::rejects<std::out_of_range>([] { Span invalid(Layout{}, (1u << 31) - 1, 2); });
  Span last(full, UINT64_MAX, 1);
  auto final_byte = last.write(0, 0, Bytes{9});
  REQUIRE(final_byte.strobe == (uint64_t{1} << 63));
  REQUIRE(final_byte.data[63] == 9);
  check::rejects([&] { last.write(0, 0, Bytes{1}, Bytes{3}); });
  check::rejects([&] { last.write(0, 0, {}); });
  Bytes empty;
  check::rejects([&] { last.unpack(0, {}, empty); });
}

void fragments() {
  check::Random random(1359);
  Layout layout;
  for (uint32_t i = 0; i < 512; ++i) {
    auto start = random.next() % 96;
    auto length = 1 + random.next() % 310;
    Span span(layout, start, length);
    Bytes want(length), enable(length), out(length);
    for (uint32_t k = 0; k < length; ++k) {
      want[k] = static_cast<uint8_t>(random.next());
      enable[k] = random.next() & 1;
    }
    for (size_t part = 0; part < span.count(); ++part) {
      auto op = span.write(part, 2, want, enable);
      REQUIRE(op.kind == Kind::write && op.tag == 2);
      Beat origin;
      origin.fill(25);
      auto stored = merge(origin, op.data, op.strobe);
      for (size_t lane = 0; lane < 64; ++lane) {
        uint64_t position = 64 * op.address + lane;
        bool selected = position >= start && position < start + length && enable[position - start];
        REQUIRE(stored[lane] == (selected ? want[position - start] : 25));
      }
      span.unpack(part, stored, out);
    }
    for (size_t k = 0; k < length; ++k) {
      REQUIRE(out[k] == (enable[k] ? want[k] : 25));
    }
  }
}

void suspect_echo() {
  Guard guard(Ownership(Layout{}, {1, 3, 8}));
  std::vector<Client> clients(1);
  clients[0].access = Access{Kind::write, 0, 3, Beat{4}, 1};
  REQUIRE(guard.advance(clients, true, nullptr) == 0);
  clients[0].access = Access{Kind::read, 0, 5};
  REQUIRE(guard.advance(clients, true, nullptr) == 0);
  clients[0].access.reset();
  auto tag = guard.request()->tag;
  Response malformed{tag, true};
  guard.advance(clients, true, &malformed);
  REQUIRE(guard.fault() && guard.stats().direction_mismatches == 1);
  for (int i = 0; i < 8; ++i) {
    REQUIRE(!guard.request() && !guard.result(0));
    guard.advance(clients, true, nullptr);
  }
  Response proper{tag, false, true, false, Beat{99}};
  guard.advance(clients, true, &proper);
  guard.advance(clients, true, nullptr);
  REQUIRE(guard.result(0)->error && !guard.result(0)->corrected);
  REQUIRE(guard.stats().masked_merges == 0);
  REQUIRE(!guard.request()->write && guard.request()->tag != tag);
  auto next = guard.request()->tag;
  guard.advance(clients, true, &proper);
  REQUIRE(guard.stats().unowned_replies == 1);
  clients[0].ready = true;
  proper.tag = next;
  guard.advance(clients, true, &proper);
  guard.advance(clients, true, nullptr);
  REQUIRE(!guard.result(0)->error && guard.result(0)->corrected);
  REQUIRE(guard.result(0)->data == Beat{99});

  Guarded joined(Ownership(Layout{}, {1, 3, 8}), {});
  std::vector<Feedback> inputs(2);
  check::rejects([&] { joined.advance({}, inputs); });
  inputs[1].completion = Completion{128};
  check::rejects([&] { joined.advance(clients, inputs); });
  REQUIRE(!joined.guard().stats().cycles && !joined.controller().stats().cycles);
}

void tensor_transfer() {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.service.zero_fill = true;
  config.depth = 2;
  config.service.pending = 2;
  GuardedStack stack("tensor", config, GuardConfig{3, 7, 8});
  platform.reset();
  constexpr uint64_t base = 109;
  constexpr uint64_t rows = 48;
  constexpr uint64_t columns = 61;
  constexpr uint32_t ends[] = {0, 17, 38, 61};
  Program writes;
  writes.clients.resize(3);
  Bytes wanted(rows * columns);
  for (uint32_t c = 0; c < 3; ++c) {
    auto& client = writes.clients[c];
    client.credits = 5;
    auto width = ends[c + 1] - ends[c];
    for (uint32_t row = 0; row < rows; ++row) {
      auto offset = row * columns + ends[c];
      Bytes values(width);
      Bytes enable(width);
      for (size_t i = 0; i < width; ++i) {
        values[i] = static_cast<uint8_t>(c + i * 9 + row);
        enable[i] = (i + row) % 7 != 0;
        wanted[offset + i] = enable[i] ? values[i] : 0;
      }
      client.transfers.push_back({Kind::write, base + offset, width, values, enable, row});
    }
  }
  auto& model = stack.controller().view();
  auto stored = execute(stack, writes);
  REQUIRE(platform.idle() && !stack.pending_data());
  uint64_t dependencies = 0;
  for (uint32_t c = 0; c < 3; ++c) {
    auto& report = stored.clients[c];
    auto& stats = model.guard().client_stats(c);
    REQUIRE(stats.retired == report.received && stats.accepted == report.submitted);
    REQUIRE(report.submitted > rows && !stats.failed && !stats.corrected);
    REQUIRE(stats.max_latency && report.peak_outstanding <= 5);
    for (auto& transfer : report.transfers) {
      REQUIRE(transfer.data.empty());
      for (auto& part : transfer.fragments) {
        REQUIRE(part.submitted < part.admitted && part.admitted < part.retired);
        REQUIRE(part.retired < part.received && part.received <= stored.elapsed);
      }
    }
    dependencies += stats.dependencies;
  }
  REQUIRE(dependencies > 0 && model.guard().stats().masked_merges > 0);
  Program reads;
  reads.clients.resize(3);
  reads.clients[0].transfers = {{Kind::read, base, wanted.size()}};
  reads.clients[1].transfers = {{Kind::read, 0, base}};
  reads.clients[2].transfers = {{Kind::read, base + wanted.size(), 36}};
  auto received = execute(stack, reads);
  REQUIRE(received.clients[0].transfers.front().data == wanted);
  REQUIRE(received.clients[1].transfers.front().data == Bytes(base));
  REQUIRE(received.clients[2].transfers.front().data == Bytes(36));
  REQUIRE(!model.guard().fault());
  REQUIRE(model.guard().ownership().config().depth == 7);
  REQUIRE(received.elapsed + stored.elapsed == platform.cycles());
  std::cout << "Strided tensor " << rows << "x" << columns << " in " << platform.cycles()
            << " cycles, " << dependencies << " beat dependencies\n";
}

void repairs() {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  for (uint32_t i = 0; i < 5; ++i) {
    config.image.push_back({i, encode(Beat{42})});
  }
  config.faults = {{1, Injection::cell_upset, 0, Codeword{1}},
                   {2, Injection::cell_upset, 0, Codeword{3}},
                   {3, Injection::cell_upset, 0, Codeword{1}},
                   {3, Injection::write_error},
                   {4, Injection::read_error}};
  GuardedStack stack("repair", config, {1, 2, 3});
  platform.reset();
  Program work;
  work.clients.resize(1);
  work.clients.front().transfers = {
      {Kind::scrub, 1, 255}, {Kind::write, 257, 1, Bytes{4}}, {Kind::read, 0, 320}};
  auto result = execute(stack, work);
  const auto& out = result.clients[0].transfers;
  REQUIRE(out[0].failed == 2 && out[0].corrected == 1);
  REQUIRE(!out[0].fragments[0].corrected && out[0].fragments[1].corrected);
  REQUIRE(out[0].fragments[2].error && out[0].fragments[3].error);
  REQUIRE(!out[0].fragments[3].corrected);
  REQUIRE(out[1].failed == 1);
  REQUIRE(out[2].failed == 1 && out[2].corrected == 1);
  REQUIRE(out[2].fragments[2].error && out[2].fragments[3].corrected);
  REQUIRE(!out[2].fragments[1].corrected);
  REQUIRE(out[2].data[128] == 0 && out[2].data[256] == 42 && out[2].data[257] == 0);
  const auto& stats = stack.controller().view().guard().stats();
  REQUIRE(stats.clean_scrubs == 1 && stats.scrub_rewrites == 2);
  REQUIRE(!stats.masked_merges && stats.writes == 2);
}

void background() {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.service.zero_fill = true;
  config.faults = {{1, Injection::cell_upset, 0, Codeword{1}}, {3, Injection::read_error}};
  GuardedStack stack("walk", config, {});
  auto& device = stack.controller();
  auto walker = Walker::attach("patrol", device, 2, 1);
  check::rejects<std::logic_error>([&] { Walker::attach("other", device, 2, 1); });
  platform.reset();
  Program foreground;
  foreground.clients.resize(3);
  check::rejects<std::logic_error>([&] { execute(stack, foreground); });

  walker->sweeps.send(Sweep{3, 0, 320, 10, 1000, 4});
  walker->foreground.send(true);
  device.requests[0].send(Access{Kind::write, 10, 9, Beat{97}, UINT64_MAX});
  bool done = false;
  for (uint32_t i = 0; i < 2000 && walker->summaries.empty(); ++i) {
    if (i == 10) {
      walker->foreground.send(false);
    } else if (i == 11) {
      walker->controls.send(Control{3, Action::pause});
    } else if (i == 29) {
      REQUIRE(walker->view().paused());
      walker->controls.send(Control{3, Action::resume});
    }
    if (!device.responses[0].empty()) {
      REQUIRE(!done && device.responses[0].peek().tag == 9);
      REQUIRE(!device.responses[0].peek().error);
      done = true;
      device.responses[0].pop();
    }
    platform.tick();
  }
  REQUIRE(done && !walker->summaries.empty());
  auto summary = walker->summaries.peek();
  REQUIRE(summary.attempted == 4 && summary.next == 192);
  REQUIRE(summary.clean == 2 && summary.repaired == 1);
  REQUIRE(summary.failure == ScrubStatus::media_error && summary.status == Termination::media_error);
  REQUIRE(walker->view().stats().paused_cycles && walker->view().stats().yielded_cycles);
  REQUIRE(walker->view().port().stats().revocations == 1);
  REQUIRE(!walker->view().fault() && !walker->view().busy());
  walker->sweeps.send(Sweep{4, 64, 128, 1, 1000, 1});
  for (unsigned i = 0; i < 500; ++i) {
    platform.tick();
  }
  REQUIRE(walker->view().stats().summary_stalls > 0);
  REQUIRE(walker->summaries.peek().tag == 3);
  walker->summaries.pop();
  platform.tick();
  REQUIRE(walker->summaries.empty());
  platform.tick();
  REQUIRE(!walker->summaries.empty());
  auto second = walker->summaries.peek();
  REQUIRE(second.tag == 4 && second.status == Termination::done);
  REQUIRE(second.clean == 1 && !second.repaired);
  walker->summaries.pop();
  while (!platform.idle()) {
    REQUIRE(platform.cycles() < 3000);
    platform.tick();
  }
  REQUIRE(!stack.pending_data() && !walker->view().busy());
  platform.reset();
  REQUIRE(!walker->view().stats().runs);
}

void invalid() {
  Ownership one(Layout{}, {1, 1, 1});
  Patrol patrol(one);
  PatrolInput input;
  input.sweep = Sweep{1, 0, 64, 1u << 26, 100, 1};
  check::rejects([&] { patrol.advance(input); });
  input.sweep = {};
  input.control = Control{0, static_cast<Action>(4)};
  check::rejects([&] { patrol.advance(input); });
  input.control = {};
  input.result = Result{Kind::scrub, 2};
  check::rejects([&] { patrol.advance(input); });
  REQUIRE(!patrol.busy() && !patrol.fault());
  Program p;
  check::rejects([&] { p.validate(one); });
  p.clients.resize(1);
  check::rejects([&] { p.validate(one); });
  auto& s = p.clients.front();
  s.credits = 2;
  s.transfers = {{Kind::write, 0, 2, Bytes(1)}};
  check::rejects([&] { p.validate(one); });
  s.transfers = {{Kind::read, 0, 1, Bytes(1)}};
  check::rejects([&] { p.validate(one); });
  s.transfers = {{Kind::write, 1, 2, Bytes(2), Bytes{0, 5}}};
  check::rejects([&] { p.validate(one); });
  s.transfers = {{Kind::read, 63, 10}};
  p.fragment_limit = 1;
  check::rejects<std::length_error>([&] { p.validate(one); });
  p.fragment_limit = 2;
  p.deadline = 1;
  check::rejects([&] { p.validate(one); });
  s.transfers = {{Kind::read, 0, 10}};
  Run active;
  GuardedStack stack("limited", {}, {1, 1, 1});
  vortex::SimPlatform::instance().reset();
  check::rejects<std::runtime_error>([&] { execute(stack, p); });
  check::rejects<std::logic_error>([&] { execute(stack, p); });
}

void verify() {
  limits();
  fragments();
  suspect_echo();
  tensor_transfer();
  repairs();
  background();
  invalid();
}

} // namespace

int main() {
  return check::run("Guard native", verify);
}

// SPDX-License-Identifier: Apache-2.0
#include "check.h"
#include "hbm/experiment.h"
#include "b2/secded.h"

#include <algorithm>
#include <limits>
#include <sstream>

namespace {

using namespace vortex::b2::hbm;

void address_fields() {
  Geometry g;
  g.channels = 128;
  g.banks = 256;
  g.row_bits = 32;
  g.column_bits = 11;
  g.tag_bits = 32;
  g.slots = 256;
  g.generation_bits = 24;
  Layout full(g);
  REQUIRE(full.address_bits() == 58);
  REQUIRE(full.from_bytes(UINT64_MAX - 63) == full.beats() - 1);
  REQUIRE(full.address(127, {255, UINT32_MAX, 2047}) == full.beats() - 1);
  REQUIRE(full.token(0xffffff, 255) == UINT32_MAX);
  REQUIRE(full.next_generation(0xffffff) == 0);
  full.check(Request{0, UINT32_MAX});
  check::rejects([&] { full.from_bytes(1); });
  check::rejects<std::out_of_range>([&] { full.address(128, {}); });
  check::rejects<std::out_of_range>([&] { full.locate(full.beats()); });
  check::rejects<std::out_of_range>([&] { full.token(1u << 24, 0); });
  check::rejects<std::out_of_range>([&] { full.token(0, 256); });
  g.column_bits = 12;
  check::rejects([&] { Layout invalid(g); });
  g = {};
  g.channels = 3;
  check::rejects([&] { Layout invalid(g); });
  g.channels = 1;
  g.groups = 3;
  check::rejects([&] { Layout invalid(g); });
  g.groups = 2;
  g.slots = 3;
  Layout three(g);
  REQUIRE(three.token(1, 2) == 6);
  check::rejects([&] { three.check(Completion{32}); });
  check::rejects([&] { three.check(Request{0, 256}); });
  Timing constraints;
  constraints.refresh_period = 7;
  check::rejects([&] { constraints.validate(8); });
  constraints.refresh_period = 100;
  constraints.four_activates = 65537;
  check::rejects([&] { constraints.validate(8); });

  Layout standard;
  check::Random random(449);
  for (int i = 0; i < 2000; ++i) {
    uint32_t address = random.next() & ((1u << 25) - 1);
    auto loc = standard.locate(address);
    REQUIRE(standard.channel(address) == address % 2);
    REQUIRE(loc.column == ((address >> 1) & 63));
    REQUIRE(loc.bank == ((address >> 7) & 7));
    REQUIRE(loc.row == address >> 10);
    REQUIRE(standard.address(address % 2, loc) == address);
  }
}

void toggle(Codeword& payload, size_t bit) {
  payload[bit / 8] ^= uint8_t(1u << (bit % 8));
}

void repair() {
  REQUIRE(encode({}) == Codeword{});
  auto data = check::Random(343).bytes<Beat>();
  auto code = encode(data);
  REQUIRE(decode(code).data == data);
  REQUIRE(decode(code).corrected_lanes == 0);
  for (unsigned i = 0; i < 576; ++i) {
    auto bad = code;
    toggle(bad, i);
    auto one = decode(bad);
    REQUIRE(one.data == data && one.repaired == code);
    REQUIRE(one.corrected_lanes == (1u << (i / 72)));
    REQUIRE(one.failed_lanes == 0);
    for (unsigned j = i + 1; j / 72 == i / 72; ++j) {
      auto twice = bad;
      toggle(twice, j);
      auto two = decode(twice);
      REQUIRE(two.data == Beat{});
      REQUIRE(two.failed_lanes == (1u << (i / 72)));
      REQUIRE(two.corrected_lanes == 0);
    }
    toggle(bad, (i + 72) % 576);
    auto distinct = decode(bad);
    REQUIRE(distinct.data == data && distinct.repaired == code);
    REQUIRE(distinct.corrected_lanes == ((1u << (i / 72)) | (1u << ((i / 72 + 1) % 8))));
  }
}

void refresh() {
  Geometry g;
  g.banks = g.groups = 1;
  Timing t;
  t.refresh_period = 3;
  t.refresh_recovery = 1;
  Scheduler scheduler(Layout(g), t);
  for (uint32_t i = 0; i < 5; ++i) {
    scheduler.advance(nullptr, false);
  }
  REQUIRE(scheduler.command()->op == Operation::refresh);
  REQUIRE(scheduler.stats().due_refreshes == 1);
  scheduler.advance(nullptr, true);
  REQUIRE(scheduler.stats().due_refreshes == 2);
  REQUIRE(!scheduler.overdue() && !scheduler.command());
  scheduler.advance(nullptr, false);
  REQUIRE(scheduler.command()->op == Operation::refresh);
  scheduler.advance(nullptr, false);
  scheduler.advance(nullptr, false);
  REQUIRE(scheduler.overdue());
  REQUIRE(scheduler.stats().missed_refreshes == 1);
  scheduler.reset();
  REQUIRE(!scheduler.overdue() && !scheduler.command() && scheduler.cycle() == 0);

  g.banks = 4;
  t.refresh_period = 31;
  Scheduler staggered(Layout(g), t);
  for (unsigned i = 0; i < 124; ++i) {
    auto count = staggered.stats().due_refreshes;
    staggered.advance(nullptr, true);
    unsigned pos = i % 31;
    bool due = pos == 7 || pos == 15 || pos == 23 || pos == 30;
    REQUIRE(staggered.stats().due_refreshes == count + due);
    REQUIRE(!staggered.overdue());
  }
}

void protocol() {
  Geometry g;
  g.slots = 1;
  Controller model{Layout(g)};
  Request request{0, 12};
  std::vector<Feedback> inputs(2, Feedback{true, {}});
  check::rejects([&] { model.advance(&request, true, {}); });
  REQUIRE(model.stats().cycles == 0);
  REQUIRE(model.advance(&request, true, inputs));
  REQUIRE(model.admission({0, 13}) == Admission::full);
  REQUIRE(model.admission({1, 12}) == Admission::duplicate);
  REQUIRE(model.admission({1, 13}) == Admission::ready);
  auto data = check::Random(425).bytes<Beat>();
  for (unsigned cycle = 1; cycle < 11; ++cycle) {
    auto cmd = model.command(0);
    REQUIRE(bool(cmd) == (cycle == 2));
    if (cmd) {
      REQUIRE(cmd->op == Operation::activate);
    }
    REQUIRE(!model.advance(&request, false, inputs));
  }
  auto cmd = model.command(0);
  REQUIRE(cmd && cmd->op == Operation::read && cmd->token == 2);
  inputs[0].completion = Completion{2, false, encode(data)};
  model.advance(nullptr, false, inputs);
  inputs[0].completion.reset();
  REQUIRE(model.port_stats(0).coincident_completions == 1);
  REQUIRE(!model.response());
  model.advance(nullptr, false, inputs);
  REQUIRE(model.response()->data == data);
  for (int i = 0; i < 4; ++i) {
    REQUIRE(!model.advance(&request, false, inputs));
    REQUIRE(model.response()->tag == 12 && model.response()->data == data);
  }
  REQUIRE(!model.advance(&request, true, inputs));
  REQUIRE(!model.response());
  REQUIRE(model.stats().duplicates == 15);
  REQUIRE(model.port_stats(0).max_response_latency == 17);
  REQUIRE(model.advance(&request, true, inputs));
  while (!model.command(0)) {
    REQUIRE(model.stats().cycles < 50);
    model.advance(nullptr, true, inputs);
  }
  REQUIRE(model.command(0)->token == 4);
  inputs[0].completion = Completion{2};
  model.advance(nullptr, true, inputs);
  REQUIRE(model.protocol_fault(0) && !model.fault(1));
  REQUIRE(model.stats().live == 1);
  inputs[0].completion = Completion{4};
  model.advance(nullptr, true, inputs);
  inputs[0].completion.reset();
  model.advance(nullptr, true, inputs);
  REQUIRE(model.response()->error);
  model.advance(nullptr, true, inputs);
  REQUIRE(model.advance(&request, true, inputs));
  REQUIRE(model.port_stats(0).rejected_on_fault == 1);
  model.advance(nullptr, true, inputs);
  REQUIRE(model.response()->error);
  model.reset();
  REQUIRE(model.stats().cycles == 0 && !model.stats().live);
  REQUIRE(!model.response() && !model.fault(0));
}

void medium() {
  MediaTiming t;
  Layout layout;
  Codeword value{42};
  t.read = 8;
  t.write = t.pending = 2;
  t.capacity = 1;
  Media m(layout, 0, t, {{0, value}});
  Command activate;
  Command read{Operation::read, {}, 8};
  Command write{Operation::write, {}, 9, Codeword{3}};
  Command precharge{Operation::precharge};
  check::rejects([&] { m.advance(&read, true); });
  check::rejects([&] { m.advance(&precharge, true); });
  REQUIRE(m.advance(&activate, true));
  check::rejects([&] { m.advance(&activate, true); });
  REQUIRE(m.advance(&read, true));
  check::rejects([&] { m.advance(&read, true); });
  REQUIRE(m.advance(&write, true));
  REQUIRE(!m.ready(Operation::read));
  REQUIRE(m.ready(Operation::precharge));
  REQUIRE(m.pending() == 2 && m.cycle() == 3);
  REQUIRE(!m.completion());
  REQUIRE(!m.advance(&read, false));
  for (unsigned i = 4; i < 12; ++i) {
    REQUIRE(m.completion() && m.completion()->token == 9);
    REQUIRE(!m.advance(&read, false));
  }
  REQUIRE(!m.advance(&read, true));
  REQUIRE(m.completion()->token == 8 && m.completion()->payload == value);
  REQUIRE(m.stats().reordered == 1 && m.stats().return_stalls == 8);
  REQUIRE(!m.advance(nullptr, true));
  REQUIRE(!m.pending() && m.populated() == 1);
  write.location.column = 1;
  REQUIRE(m.advance(&write, false));
  REQUIRE(m.stats().failures == 1 && m.stats().committed == 1);
  m.reset();
  REQUIRE(!m.pending() && m.populated() == 1 && !m.stats().failures);
  REQUIRE(m.advance(&activate, true));
  REQUIRE(m.advance(&read, true));
  for (unsigned i = 0; i < 7; ++i) {
    REQUIRE(!m.advance(nullptr, true));
  }
  REQUIRE(m.completion() && m.completion()->payload == write.payload);

  t.column_gap = 3;
  Media sparse(layout, 0, t);
  REQUIRE(sparse.advance(&activate, true));
  REQUIRE(sparse.advance(&read, true));
  REQUIRE(!sparse.advance(&write, true));
  REQUIRE(!sparse.advance(&write, true));
  REQUIRE(sparse.advance(&write, true));
  REQUIRE(sparse.stats().failures == 1 && sparse.stats().committed == 1);
  check::rejects([&] { Media invalid(layout, 2, t); });
  check::rejects([&] { Media invalid(layout, 0, t, {{1, value}}); });
  check::rejects([&] { Media invalid(layout, 0, t, {}, {{1, Injection::read_error}}); });
  check::rejects([&] { Media invalid(layout, 0, t, {}, {{0, Injection::cell_upset}}); });
  std::vector<Fault> conflict{{0, Injection::read_error}, {0, Injection::read_error}};
  check::rejects([&] { Media invalid(layout, 0, t, {}, conflict); });
  t.capacity = 2;
  check::rejects([&] { Media invalid(layout, 0, t, {{0, value}, {0, value}}); });
  t.pending = 257;
  check::rejects([&] { t.validate(); });
}

class Run {
public:
  Run() {
    REQUIRE(vortex::SimPlatform::instance().initialize());
  }

  ~Run() {
    vortex::SimPlatform::instance().finalize();
  }
};

void faults() {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.image.emplace_back(Seed{0, encode(Beat{17})});
  config.faults = {{0, Injection::write_error},
                   {0, Injection::read_upset, 0, Codeword{3}},
                   {0, Injection::cell_upset, 2, Codeword{1}},
                   {0, Injection::read_error, 4}};
  Stack stack("faults", config);
  platform.reset();
  Traffic t;
  t.submissions = {{{0, 2, true, Beat{93}}}, {{0, 2}}, {{0, 2}}, {{0, 2}},
                   {{0, 2}}, {{0, 2}}, {{0, 2, true, Beat{94}}}, {{0, 2}}, {{1, 2}}};
  auto report = simulate(stack, t);
  REQUIRE(report.failed == 4);
  REQUIRE(report.corrected == 2);
  auto& out = report.transfers;
  REQUIRE(out[0].response.error && out[1].response.error);
  REQUIRE(!out[2].response.corrected && out[2].response.data == Beat{17});
  REQUIRE(out[3].response.corrected && out[3].response.data == Beat{17});
  REQUIRE(out[4].response.corrected && out[4].response.data == Beat{17});
  REQUIRE(out[5].response.error && !out[6].response.error);
  REQUIRE(out[7].response.data == Beat{94});
  REQUIRE(out[8].response.error);
  REQUIRE(stack.backing(0).view().stats().injected == 4);
  REQUIRE(stack.backing(0).view().stats().committed == 1);
  REQUIRE(stack.controller().view().port_stats(0).uncorrectable_beats == 1);
  REQUIRE(platform.idle() && !stack.pending_data());

  platform.reset();
  t.submissions = {{{0, 2}}, {{0, 2, true, Beat{47}}}, {{0, 2}}};
  report = simulate(stack, t);
  REQUIRE(report.failed == 0 && report.corrected == 0);
  REQUIRE(report.transfers[0].response.data == Beat{94});
  REQUIRE(report.transfers[2].response.data == Beat{47});
  REQUIRE(stack.backing(0).view().stats().injected == 0);
  t.submissions.clear();
  REQUIRE(simulate(stack, t).elapsed == 0);
}

void traffic(uint32_t channels, uint32_t depth) {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.geometry.channels = channels;
  config.depth = depth;
  config.service.pending = 3;
  config.service.column_gap = 7;
  config.service.read = 19;
  config.service.write = 8;
  Stack stack("bounded", config);
  platform.reset();
  auto& device = stack.controller();
  auto& model = device.view();
  REQUIRE(device.requests.capacity() == depth);
  REQUIRE(device.responses.capacity() == depth);
  REQUIRE(device.commands.size() == channels);
  check::Random random(4295);
  Traffic t;
  constexpr size_t length = 256;
  for (uint32_t i = 0; i < length; ++i) {
    t.submissions.push_back({{i, i % 17, true, random.bytes<Beat>()}, 10});
  }
  for (uint32_t i = 0; i < length; ++i) {
    t.submissions.push_back({{length - i - 1, i % 11}, 20, i == 0});
  }
  t.pauses = {{0, 200}, {400, 560}, {712, 781}};
  uint64_t commands = 0;
  uint64_t stalled = 0;
  uint64_t captured = 0;
  std::ostringstream text;
  Trace trace(text);
  auto out = simulate(stack, t, [&](const Sample& sample) {
    REQUIRE(sample.cycle == captured++);
    for (const auto& port : sample.channels) {
      if (port.command && transfers_data(port.command->op)) {
        ++(port.input.ready ? commands : stalled);
      }
    }
    trace(sample);
  });
  REQUIRE(commands == length * 2);
  if (channels == 1) {
    REQUIRE(stalled);
  }
  REQUIRE(out.elapsed == captured);
  REQUIRE(out.peak_outstanding <= 2 * depth + config.geometry.slots * channels);
  REQUIRE(out.peak_outstanding > 1);
  REQUIRE(out.failed == 0 && out.corrected == 0);
  REQUIRE(out.ingress_stalls > 0 && out.sink_stalls > 0 && out.fence_stalls > 0);
  REQUIRE(out.transfers.front().sent == 10);
  REQUIRE(out.transfers.front().admitted == 11);
  REQUIRE(out.transfers.size() == length * 2);
  REQUIRE(model.stats().response_stalls);
  REQUIRE(platform.idle() && !stack.pending_data());
  uint64_t fence = out.transfers.at(length).sent;
  for (size_t i = 0; i < out.transfers.size(); ++i) {
    const auto& life = out.transfers[i];
    REQUIRE(life.sent < life.admitted && life.admitted < life.retired);
    REQUIRE(life.retired < life.received && life.received <= captured);
    REQUIRE(life.response.write == (i < length));
    if (i < length) {
      REQUIRE(life.received <= fence);
    } else {
      REQUIRE(life.response.data == t.submissions[2 * length - i - 1].request.data);
    }
  }
  for (uint32_t c = 0; c < channels; ++c) {
    const auto& backing = stack.backing(c).view();
    REQUIRE(!model.fault(c));
    REQUIRE(model.port_stats(c).delivered == 2 * length / channels);
    REQUIRE(backing.populated() == length / channels);
    REQUIRE(backing.cycle() == captured);
    REQUIRE(backing.stats().peak_returns <= 3);
  }
  auto csv = text.str();
  REQUIRE(csv.find("11,request,,1,write,0,0,,,,ready,") != std::string::npos);
  REQUIRE(csv.find(",response,,0,write,") != std::string::npos);
  REQUIRE(csv.find(",completion,0,1,") != std::string::npos);
  std::istringstream lines(csv);
  std::string line;
  while (std::getline(lines, line)) {
    REQUIRE(std::count(line.begin(), line.end(), ',') == 11);
  }
  std::cout << channels << " channels depth " << depth << ", " << captured << " edges, "
            << out.reordered << " requests retired out of order\n";
}

void terminal_refresh() {
  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.geometry.channels = 1;
  config.geometry.banks = 1;
  config.geometry.groups = 1;
  config.timing.refresh_period = 32;
  config.timing.refresh_recovery = 64;
  config.service.zero_fill = true;
  Stack stack("terminal", config);
  platform.reset();
  Traffic t;
  t.submissions = {{{0}}};
  t.pauses = {{0, 96}};
  std::ostringstream csv;
  Trace trace(csv);
  size_t edges = 0;
  auto report = simulate(stack, t, [&](const Sample& sample) {
    REQUIRE(sample.cycle == edges++);
    trace(sample);
  });
  REQUIRE(report.elapsed == 96 && edges == 96);
  REQUIRE(stack.controller().view().refresh_overdue(0));
  auto prefix = csv.str();
  REQUIRE(prefix.find(",fault,") == std::string::npos);
  trace.finish(stack.controller());
  REQUIRE(csv.str() == prefix + "96,fault,0,0,refresh,,,,,,set,\n");
  check::rejects<std::logic_error>([&] { trace.finish(stack.controller()); });
}

void diagnostics() {
  std::ostringstream stream;
  Trace trace(stream);
  Sample sample;
  check::rejects([&] { trace(sample); });
  sample.channels.resize(1);
  sample.channels[0].protocol_fault = true;
  trace(sample);
  check::rejects([&] { trace(sample); });
  sample.cycle = 1;
  sample.channels[0].overdue = true;
  trace(sample);
  sample.cycle = 2;
  sample.channels[0] = {};
  trace(sample);
  REQUIRE(stream.str().find("0,fault,0,0,protocol,,,,,,set,") != std::string::npos);
  REQUIRE(stream.str().find("1,fault,0,0,refresh,,,,,,set,") != std::string::npos);
  REQUIRE(stream.str().find("2,fault,0,0,refresh,,,,,,clear,") != std::string::npos);
  stream.setstate(std::ios::badbit);
  check::rejects<std::runtime_error>([&] { Trace invalid(stream); });
  sample.cycle = 3;
  check::rejects<std::runtime_error>([&] { trace(sample); });

  Run active;
  auto& platform = vortex::SimPlatform::instance();
  StackConfig config;
  config.depth = 0;
  check::rejects([&] { Stack invalid("bad", config); });
  config.depth = 1;
  config.service.zero_fill = true;
  Stack stack("diagnostics", config);
  platform.reset();
  Traffic t;
  t.pauses = {{2, 4}, {3, 5}};
  check::rejects([&] { simulate(stack, t); });
  t.pauses.clear();
  t.submissions = {{{0}, 3}, {{1}, 2}};
  check::rejects([&] { simulate(stack, t); });
  REQUIRE(platform.cycles() == 0);
  t.submissions = {{{0}}};
  auto zero = simulate(stack, t);
  REQUIRE(!zero.failed && zero.transfers[0].response.data == Beat{});
  t.deadline = 1;
  check::rejects<std::runtime_error>([&] { simulate(stack, t); });
  REQUIRE(!platform.idle());
  check::rejects<std::logic_error>([&] { simulate(stack, t); });
}

void verify() {
  address_fields();
  repair();
  refresh();
  protocol();
  medium();
  faults();
  traffic(1, 1);
  traffic(2, 2);
  traffic(64, 4);
  terminal_refresh();
  diagnostics();
}

} // namespace

int main() {
  return check::run("HBM native", verify);
}

// SPDX-License-Identifier: Apache-2.0
#include "pair.h"
#include "b2/secded.h"

#include <VGuard.h>
#include <VGuarded.h>
#include <sstream>

namespace {

using namespace pair;

Access random_access(check::Random& random) {
  uint64_t strobe = (uint64_t{random.next()} << 32) | random.next();
  switch (random.next() % 4) {
  case 0:
    strobe = 0;
    break;
  case 1:
    strobe = UINT64_MAX;
    break;
  default:
    break;
  }
  return {static_cast<Kind>(random.next() % 4), random.next() % 7, random.next() % 5,
          random.bytes<Beat>(), strobe};
}

void populate(check::Random& random, std::vector<Client>& inputs) {
  for (auto& client : inputs) {
    if (!client.access && random.next() % 4) {
      client.access = random_access(random);
    }
    client.ready = random.next() % 3 == 0;
  }
}

void guard_only() {
  VGuard dut;
  reset(dut);
  Guard guard(Ownership(Layout{}, {4, 5, 8}));
  std::vector<Client> inputs(4);
  check::Random random(456);
  std::vector<Response> waiting;
  for (unsigned i = 0; i < 25000; ++i) {
    ++check::cycle;
    populate(random, inputs);
    clients(dut, inputs);
    auto admitted = guard.admission(inputs);
    auto& native = guard.request();
    dut.native_req_ready = (random.next() % 3 != 0);
    if (native && dut.native_req_ready) {
      waiting.push_back({native->tag, native->write, bool(random.next() & 1),
                         random.next() % 7 == 0, random.bytes<Beat>()});
    }
    REQUIRE(waiting.size() <= 5);
    std::optional<Response> reply;
    if (random.next() % 89 == 0) {
      reply = Response{255};
    } else if (!waiting.empty() && random.next() % 2 != 0) {
      auto index = random.next() % waiting.size();
      reply = waiting[index];
      if (random.next() % 8) {
        waiting.erase(waiting.begin() + index);
      } else {
        reply->write = !reply->write;
      }
    }
    dut.native_rsp_valid = reply.has_value();
    if (reply) {
      dut.native_rsp_tag = reply->tag;
      dut.native_rsp_write = reply->write;
      dut.native_rsp_corrected = reply->corrected;
      dut.native_rsp_error = reply->error;
      check::write(dut.native_rsp_data, reply->data);
    }
    dut.eval();
    REQUIRE(dut.req_ready == (admitted ? (1u << *admitted) : 0));
    REQUIRE(bool(dut.protocol_fault) == guard.fault());
    REQUIRE(dut.native_rsp_ready);
    REQUIRE(bool(dut.native_req_valid) == native.has_value());
    if (native) {
      REQUIRE(dut.native_req_beat == native->address);
      REQUIRE(dut.native_req_tag == native->tag);
      REQUIRE(bool(dut.native_req_write) == native->write);
      REQUIRE(check::read<Beat>(dut.native_req_data) == native->data);
    }
    for (uint32_t c = 0; c < inputs.size(); ++c) {
      client_result(dut, c, guard.result(c));
    }
    auto actual = guard.advance(inputs, dut.native_req_ready, reply ? &*reply : nullptr);
    REQUIRE(actual == admitted);
    if (actual) {
      inputs[*actual].access.reset();
    }
    edge(dut);
  }
  const auto& stats = guard.stats();
  REQUIRE(stats.peak == 5);
  REQUIRE(stats.simultaneous_releases && stats.coincident_replies && stats.native_stalls);
  REQUIRE(stats.clean_scrubs && stats.scrub_rewrites && stats.masked_merges);
  REQUIRE(stats.unowned_replies && stats.direction_mismatches && stats.local);
  for (uint32_t c = 0; c < inputs.size(); ++c) {
    const auto& count = guard.client_stats(c);
    REQUIRE(count.duplicate_stalls && count.capacity_stalls && count.contention_stalls);
    REQUIRE(count.scrub_stalls && count.response_stalls && count.dependencies);
  }
  std::cout << "Direct guard " << stats.cycles << " edges, " << stats.coincident_replies
            << " coincident replies and " << stats.simultaneous_releases << " paired releases\n";
  dut.final();
}

void compare(VGuarded& dut, const GuardSample& sample) {
  ++check::cycle;
  clients(dut, sample.clients);
  dut.phy_cmd_ready = 0;
  dut.phy_cpl_valid = 0;
  dut.phy_cpl_error = 0;
  for (uint32_t c = 0; c < 2; ++c) {
    const auto& input = sample.native.channels.at(c).input;
    if (input.ready) {
      dut.phy_cmd_ready |= 1u << c;
    }
    if (input.completion) {
      auto& record = *input.completion;
      dut.phy_cpl_valid |= 1u << c;
      dut.phy_cpl_error |= unsigned(record.error) << c;
      dut.phy_cpl_token[c] = record.token;
      check::write(dut.phy_cpl_rcode[c], record.payload);
    }
  }
  dut.eval();
  REQUIRE(dut.req_ready == (sample.admission ? (1u << *sample.admission) : 0));
  REQUIRE(bool(dut.guard_protocol_fault) == sample.fault);
  for (uint32_t c = 0; c < 3; ++c) {
    client_result(dut, c, sample.results.at(c));
  }
  for (uint32_t c = 0; c < 2; ++c) {
    const auto& signals = sample.native.channels[c];
    REQUIRE(bit(dut.refresh_overdue, c) == signals.overdue);
    REQUIRE(bit(dut.phy_protocol_fault, c) == signals.protocol_fault);
    REQUIRE(bit(dut.phy_cpl_ready, c));
    auto& cmd = signals.command;
    REQUIRE(bit(dut.phy_cmd_valid, c) == cmd.has_value());
    if (cmd) {
      REQUIRE(dut.phy_cmd_op[c] == static_cast<unsigned>(cmd->op));
      REQUIRE(dut.phy_cmd_token[c] == cmd->token);
      REQUIRE(dut.phy_cmd_bank[c] == cmd->location.bank);
      REQUIRE(dut.phy_cmd_col[c] == cmd->location.column);
      REQUIRE(dut.phy_cmd_row[c] == cmd->location.row);
      REQUIRE(check::read<Codeword>(dut.phy_cmd_wcode[c]) == cmd->payload);
    }
  }
  edge(dut);
}

void randomized_stack(VGuarded& dut) {
  Guarded model(Ownership(Layout{}, {}), {});
  reset(dut);
  GuardSample sample;
  check::Random random(348);
  std::array<std::vector<Completion>, 2> queued;
  std::vector<Feedback> in(2);
  sample.native.channels.resize(2);
  sample.clients.resize(3);
  sample.results.resize(3);
  auto& guard = model.guard();
  auto& controller = model.controller();
  for (unsigned i = 0; i < 18000; ++i) {
    if (i == 50 || i == 93 || i == 17000) {
      model.reset();
      reset(dut);
      queued = {};
      sample.clients.assign(3, {});
    }
    populate(random, sample.clients);
    sample.fault = guard.fault();
    sample.admission = guard.admission(sample.clients);
    for (uint32_t c = 0; c < 3; ++c) {
      sample.results[c] = guard.result(c);
    }
    for (uint32_t c = 0; c < 2; ++c) {
      auto& signals = sample.native.channels[c];
      signals.command = controller.command(c);
      signals.overdue = controller.refresh_overdue(c);
      signals.protocol_fault = controller.protocol_fault(c);
      auto& result = in[c];
      result = {bool(random.next() & 1), {}};
      if (result.ready && signals.command && transfers_data(signals.command->op)) {
        auto code = encode(random.bytes<Beat>());
        code[0] ^= random.next() % 4;
        queued[c].push_back({signals.command->token, random.next() % 25 == 0, code});
      }
      REQUIRE(queued[c].size() <= 8);
      if (i == 15000 && !c) {
        result.completion = Completion{63};
      } else if (!queued[c].empty() && random.next() % 4 == 0) {
        auto index = random.next() % queued[c].size();
        result.completion = queued[c][index];
        queued[c].erase(queued[c].begin() + index);
      }
      signals.input = result;
    }
    compare(dut, sample);
    auto client = model.advance(sample.clients, in);
    REQUIRE(client == sample.admission);
    if (client) {
      sample.clients[*client].access.reset();
    }
    if (i == 16000) {
      REQUIRE(controller.protocol_fault(0));
      REQUIRE(!controller.fault(1) && !guard.fault());
      REQUIRE(controller.port_stats(0).rejected_on_fault != 0);
    }
  }
}

void streams(VGuarded& dut) {
  reset(dut);
  auto& platform = vortex::SimPlatform::instance();
  REQUIRE(platform.initialize());
  StackConfig stack;
  stack.depth = 1;
  stack.service.zero_fill = true;
  stack.service.pending = 1;
  stack.service.column_gap = 4;
  stack.faults = {{2, Injection::cell_upset, 0, Codeword{1}},
                  {3, Injection::read_upset, 0, Codeword{3}}};
  GuardedStack system("guarded", stack, {});
  platform.reset();
  Program p;
  p.clients.resize(3);
  for (size_t i = 0; i < p.clients.size(); ++i) {
    auto& stream = p.clients[i];
    stream.credits = 2;
    stream.pauses = {{0, 300}, {600, 800}};
    for (unsigned j = 0; j < 40; ++j) {
      uint64_t address = j * 64 + i * 8;
      stream.transfers.push_back({Kind::write, address, 8, Bytes(8, static_cast<uint8_t>(j + i))});
    }
    stream.transfers.push_back({Kind::read, 31, 237, {}, {}, 50, true});
  }
  std::ostringstream csv;
  Trace trace(csv);
  auto result = execute(system, p, [&](const GuardSample& sample) {
    compare(dut, sample);
    trace(sample.native);
  });
  trace.finish(system.controller().view().controller());
  REQUIRE(platform.idle() && !system.pending_data());
  REQUIRE(csv.str().find("corrected") != std::string::npos);
  unsigned lost = 0;
  for (auto& report : result.clients) {
    REQUIRE(report.credit_stalls && report.sink_stalls && report.drain_stalls);
    REQUIRE(report.received == report.submitted);
    lost += report.transfers[3].failed;
    REQUIRE(!report.transfers.back().failed);
  }
  REQUIRE(lost == 1);
  std::cout << "Integrated guard 18000 random and " << result.elapsed << " bounded stack edges\n";
  platform.finalize();
}

void verify() {
  guard_only();
  VGuarded dut;
  randomized_stack(dut);
  streams(dut);
  dut.final();
  maintenance();
  std::cout << "Compared " << check::cycle << " guard and patrol edges\n";
}

} // namespace

int main() {
  return check::run("Guard differential", verify);
}

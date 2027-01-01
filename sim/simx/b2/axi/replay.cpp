// SPDX-License-Identifier: Apache-2.0
#include "program.h"
#include "trace.h"
#include "hbm/commands.h"

#include <iostream>
#include <string_view>

namespace {

using namespace vortex::b2;
using namespace vortex::b2::axi;

class Workload {
public:
  explicit Workload(std::istream& input)
      : commands(input) {
    start();
    for (auto op = commands.next(); !op.empty(); op = commands.next()) {
      if (op == "barrier") {
        finish();
        start();
      } else if (op == "hold") {
        batches.back().pauses.push_back(pause());
      } else {
        auto index = commands.fields.number<uint32_t>();
        if (index >= endpoints) {
          commands.fields.fail("invalid AXI port");
        }
        if (op == "grant" || op == "revoke") {
          configure(op == "grant", index);
        } else {
          traffic(op, index);
        }
      }
    }
    finish();
    uint64_t remaining = Program{}.beat_limit;
    for (auto& batch : batches) {
      batch.deadline = commands.deadline();
      batch.beat_limit = remaining;
      remaining -= batch.validate();
    }
  }

  hbm::Commands commands;
  std::vector<Program> batches;

private:
  void start() {
    if (batches.size() == 65536) {
      commands.fields.fail("too many AXI batches");
    }
    batches.emplace_back();
    configured_ = {};
    entries_ = false;
  }

  void finish() {
    if (!entries_) {
      commands.fields.fail("empty AXI batch");
    }
  }

  hbm::Pause pause() {
    return {commands.fields.number<uint64_t>(), commands.fields.number<uint64_t>()};
  }

  void configure(bool enabled, uint32_t target) {
    auto& fields = commands.fields;
    Replacement entry;
    entry.release = fields.number<uint64_t>();
    entry.request.target = target != 0;
    auto& proposal = entry.request.proposal;
    proposal.tag = fields.number<uint8_t>();
    auto& grant = proposal.grant;
    grant.enable = enabled;
    if (enabled) {
      grant.begin = fields.number<uint32_t>();
      grant.end = fields.number<uint32_t>();
      auto permissions = fields.field();
      if (permissions != "r" && permissions != "w" && permissions != "rw" && permissions != "-") {
        fields.fail("invalid AXI permissions");
      }
      grant.read = permissions.find('r') != std::string_view::npos;
      grant.write = permissions.find('w') != std::string_view::npos;
    }
    batches.back().changes.push_back(entry);
    entries_ = true;
  }

  void traffic(std::string_view name, uint32_t index) {
    auto& fields = commands.fields;
    auto& port = batches.back().ports[index];
    if (name == "burst" || name == "pause") {
      auto channel = fields.field();
      if (channel != "r" && channel != "b") {
        fields.fail("expected AXI r or b");
      }
      auto& stream = channel == "r" ? port.reads : port.writes;
      if (name == "burst") {
        auto& set = configured_[index][channel == "b"];
        if (set) {
          fields.fail("duplicate AXI burst limit");
        }
        stream.max_burst = fields.number<uint32_t>();
        set = true;
      } else {
        stream.pauses.push_back(pause());
      }
      return;
    }
    Transaction op;
    op.release = fields.number<uint64_t>();
    op.id = fields.number<uint8_t>();
    op.address = fields.number<uint64_t>();
    if (name == "read") {
      op.bytes = fields.number<uint64_t>();
      port.reads.transfers.push_back(op);
    } else if (name == "write" || name == "masked") {
      op.payload_release = fields.number<uint64_t>();
      op.data = fields.payload();
      op.bytes = op.data.size();
      if (name == "masked") {
        op.enable = fields.mask(op.bytes);
      }
      port.writes.transfers.push_back(std::move(op));
    } else {
      fields.fail("unknown AXI command");
    }
    entries_ = true;
  }

  PortsArray<std::array<bool, 2>> configured_{};
  bool entries_ = false;
};

void timing(const Timestamp& t) {
  std::cout << t.sent << ',' << t.admitted << ',' << t.retired << ',' << t.received << ',';
}

void rows(size_t batch, size_t port, const char* name, const Stream& stream, const History& history) {
  constexpr char digits[] = "0123456789abcdef";
  for (size_t i = 0; i < history.records.size(); ++i) {
    const auto& record = history.records[i];
    const auto& transfer = stream.transfers[i];
    hbm::Span span(hbm::Layout{}, transfer.address, transfer.bytes);
    for (size_t j = 0; j < record.bursts.size(); ++j) {
      auto& burst = record.bursts[j];
      std::cout << batch << ',' << port << ',' << name << ',' << i << ',' << j
                << ',' << unsigned(burst.header.id) << ',' << burst.header.address << ','
                << burst.header.beats() << ',';
      timing(burst.timing);
      for (size_t part = 0; part < burst.statuses.size(); ++part) {
        std::cout << (part ? "/" : "") << response_name(burst.statuses[part]);
      }
      std::cout << ',';
      if (!record.data.empty()) {
        auto first = span.locate(burst.first);
        auto last = span.locate(burst.first + burst.header.length);
        for (uint64_t pos = first.offset; pos < last.offset + last.length; ++pos) {
          auto value = record.data.at(pos);
          std::cout << digits[value >> 4] << digits[value & 15];
        }
      }
      std::cout << '\n';
    }
  }
}

bool report(size_t batch, const Program& program, const Report& result, bool detailed) {
  std::cerr << "batch=" << batch << " elapsed=" << result.elapsed
            << " receipt_stalls=" << result.receipt_stalls << '\n';
  bool okay = true;
  for (size_t i = 0; i < result.changes.size(); ++i) {
    auto& decision = result.changes[i];
    auto& request = program.changes[i].request;
    if (detailed) {
      std::cout << batch << ',' << request.target << ",config," << i << ",,"
                << unsigned(request.proposal.tag) << ",,,";
      timing(decision.timing);
      std::cout << decision_name(decision.status) << ",\n";
    }
    okay &= decision.status == Decision::installed || decision.status == Decision::revoked;
  }
  for (size_t i = 0; i < endpoints; ++i) {
    auto& port = result.ports[i];
    if (detailed) {
      rows(batch, i, "read", program.ports[i].reads, port.reads);
      rows(batch, i, "write", program.ports[i].writes, port.writes);
    }
    std::cerr << "port=" << i << " open=" << port.open << " drain=" << port.drain
              << " corrected=" << port.corrected << " bad_reads=" << port.reads.failed
              << " bad_writes=" << port.writes.failed << '\n';
    okay &= !port.reads.failed && !port.writes.failed;
  }
  return okay;
}

int run(std::string_view mode) {
  Workload workload(std::cin);
  hbm::Session session;
  Stack stack("axi", workload.commands.config());
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  std::optional<hbm::Trace> native;
  std::optional<Trace> bus;
  if (mode == "--trace") {
    native.emplace(std::cout);
  } else if (mode == "--bus") {
    bus.emplace(std::cout);
  } else {
    std::cout << "batch,port,kind,index,part,id,address,beats,sent,admitted,retired,received,status,bytes\n";
  }
  bool okay = true;
  for (size_t i = 0; i < workload.batches.size(); ++i) {
    auto& program = workload.batches[i];
    program.deadline -= platform.cycles();
    auto result = execute(stack, program, [&](const Sample& sample) {
      if (native) {
        (*native)(sample.native);
      } else if (bus) {
        (*bus)(sample);
      }
    });
    okay &= report(i, program, result, !native && !bus);
  }
  auto& pair = stack.controller().view();
  auto& memory = pair.memory();
  if (native) {
    native->finish(memory.controller());
  }
  for (size_t i = 0; i < endpoints; ++i) {
    auto faults = pair.port(i).signals(false).faults;
    okay &= !faults.bridge && !faults.window && !faults.drain && !memory.controller().fault(i);
  }
  okay &= !pair.coordinator().fault() && !memory.guard().fault();
  std::cerr << "cycles=" << platform.cycles() << " native_reads=" << memory.guard().stats().reads
            << " native_writes=" << memory.guard().stats().writes << " success=" << okay << '\n';
  if (!std::cout.flush() || !std::cerr.flush()) {
    throw std::runtime_error("AXI replay output failed");
  }
  return okay ? 0 : 2;
}

} // namespace

int main(int argc, char* argv[]) {
  auto mode = argc > 1 ? std::string_view(argv[1]) : std::string_view{};
  if (argc > 2 || (argc == 2 && mode != "--trace" && mode != "--bus")) {
    std::cerr << "usage: axi_replay [--trace|--bus] < commands > results.csv\n";
    return 1;
  }
  try {
    return run(mode);
  } catch (const std::exception& error) {
    std::cerr << "axi_replay: " << error.what() << '\n';
    return 1;
  }
}

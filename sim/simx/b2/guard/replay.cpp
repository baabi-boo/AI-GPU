// SPDX-License-Identifier: Apache-2.0
#include "transfer.h"
#include "hbm/commands.h"

#include <algorithm>
#include <iostream>
#include <string_view>

namespace {

using namespace vortex::b2;
using namespace vortex::b2::hbm;

Bytes payload(Records& fields) {
  auto text = fields.field();
  if (text.size() % 2) {
    fields.fail("partial write byte");
  }
  Bytes data(text.size() / 2);
  for (auto& byte : data) {
    const char* first = text.data();
    auto result = std::from_chars(first, first + 2, byte, 16);
    if (result.ec != std::errc{} || result.ptr != first + 2) {
      fields.fail("invalid write byte");
    }
    text.remove_prefix(2);
  }
  return data;
}

Bytes enable(Records& fields, size_t size) {
  auto text = fields.field();
  if (text.size() != size) {
    fields.fail("one enable digit required per write byte");
  }
  Bytes mask;
  mask.reserve(size);
  for (auto digit : text) {
    if (digit != '0' && digit != '1') {
      fields.fail("invalid enable digit");
    }
    mask.push_back(digit == '1');
  }
  return mask;
}

class Workload {
public:
  explicit Workload(std::istream& input)
      : commands(input) {
    if (commands.next() != "guard") {
      commands.fields.fail("declare the guard before client traffic");
    }
    config.clients = commands.fields.number<uint32_t>();
    config.depth = commands.fields.number<uint32_t>();
    config.client_bits = commands.fields.number<uint32_t>();
    Ownership ownership(commands.layout(), config);
    pending_.resize(config.clients);
    begin_phase();
    for (auto name = commands.next(); !name.empty(); name = commands.next()) {
      if (name == "barrier") {
        end_phase();
        begin_phase();
      } else {
        client(name);
      }
    }
    end_phase();

    uint64_t remaining = Program{}.fragment_limit;
    for (auto& program : programs) {
      program.deadline = commands.deadline();
      program.fragment_limit = remaining;
      program.validate(ownership);
      for (const auto& stream : program.clients) {
        for (const auto& transfer : stream.transfers) {
          remaining -= Span(commands.layout(), transfer.address, transfer.bytes).count();
        }
      }
    }
  }

  Commands commands;
  GuardConfig config;
  std::vector<Program> programs;

private:
  void begin_phase() {
    if ((programs.size() + 1) * config.clients > 65536) {
      commands.fields.fail("too many client phases");
    }
    auto& program = programs.emplace_back();
    program.clients.resize(config.clients);
    for (auto& stream : program.clients) {
      stream.credits = std::min<uint64_t>(8, uint64_t{1} << config.client_bits);
    }
    transfers_ = false;
    credits_ = 0;
  }

  void end_phase() {
    if (!transfers_ || std::any_of(pending_.begin(), pending_.end(), [](bool pending) {
          return pending;
        })) {
      commands.fields.fail("unfinished or empty client phase");
    }
  }

  void client(std::string_view name) {
    auto& fields = commands.fields;
    uint32_t index = fields.number<uint32_t>();
    if (index >= config.clients) {
      fields.fail("invalid guard client");
    }
    auto& stream = programs.back().clients[index];
    if (name == "pause") {
      stream.pauses.push_back({fields.number<uint64_t>(), fields.number<uint64_t>()});
    } else if (name == "credits") {
      uint64_t mask = uint64_t{1} << index;
      if (credits_ & mask) {
        fields.fail("duplicate client credits");
      }
      credits_ |= mask;
      stream.credits = fields.number<uint32_t>();
    } else if (name == "fence") {
      if (pending_[index] || stream.transfers.empty()) {
        fields.fail("empty client fence group");
      }
      pending_[index] = true;
    } else {
      Transfer request;
      request.release = fields.number<uint64_t>();
      request.address = fields.number<uint64_t>();
      request.drain_before = pending_[index];
      if (name == "read" || name == "scrub") {
        request.kind = name == "read" ? Kind::read : Kind::scrub;
        request.bytes = fields.number<uint64_t>();
      } else if (name == "write" || name == "masked") {
        request.kind = Kind::write;
        request.data = payload(fields);
        request.bytes = request.data.size();
        if (name == "masked") {
          request.enable = enable(fields, request.bytes);
        }
      } else {
        fields.fail("unknown guarded command");
      }
      stream.transfers.push_back(std::move(request));
      pending_[index] = false;
      transfers_ = true;
    }
  }

  std::vector<bool> pending_;
  uint64_t credits_ = 0;
  bool transfers_ = false;
};

void write_result(std::ostream& stream, const Layout& layout, const Transfer& op,
                  const Outcome& result, size_t phase, size_t client, size_t transfer) {
  Span span(layout, op.address, op.bytes);
  const char* kind = op.kind == Kind::read ? "read" : op.kind == Kind::write ? "write" : "scrub";
  constexpr char digits[] = "0123456789abcdef";
  for (size_t i = 0; i < result.fragments.size(); ++i) {
    auto part = span.locate(i);
    const auto& life = result.fragments[i];
    stream << phase << ',' << client << ',' << transfer << ',' << kind << ',' << life.tag
           << ',' << op.address + part.offset << ',' << part.offset << ',' << part.length
           << ',' << life.submitted << ',' << life.admitted << ',' << life.retired << ',' << life.received
           << ',' << (life.error ? "error" : life.corrected ? "corrected" : "ok") << ',';
    if (op.kind == Kind::read) {
      for (uint32_t j = 0; j < part.length; ++j) {
        auto byte = result.data.at(part.offset + j);
        stream << digits[byte >> 4] << digits[byte & 15];
      }
    }
    stream << '\n';
  }
}

bool summarize(const Guarded& model) {
  auto& guard = model.guard();
  auto& stats = guard.stats();
  std::cerr << "cycles=" << stats.cycles << " native_reads=" << stats.reads
            << " native_writes=" << stats.writes << " masked_merges=" << stats.masked_merges
            << " clean_scrubs=" << stats.clean_scrubs << " scrub_rewrites=" << stats.scrub_rewrites
            << " local=" << stats.local << " peak=" << stats.peak
            << " guard_fault=" << guard.fault() << '\n';
  bool passed = !guard.fault();
  for (uint32_t c = 0; c < guard.ownership().config().clients; ++c) {
    auto& count = guard.client_stats(c);
    std::cerr << "client=" << c << " retired=" << count.retired << " dependencies=" << count.dependencies
              << " contention=" << count.contention_stalls << " full=" << count.capacity_stalls
              << " response_stalls=" << count.response_stalls << " corrected=" << count.corrected
              << " failed=" << count.failed << '\n';
    passed = passed && !count.failed;
  }
  for (uint32_t c = 0; c < model.controller().layout().geometry().channels; ++c) {
    if (model.controller().fault(c)) {
      std::cerr << "faulted_channel=" << c << '\n';
      passed = false;
    }
  }
  return passed;
}

int run(bool chronological) {
  Workload workload(std::cin);
  Session session;
  GuardedStack stack("guard", workload.commands.config(), workload.config);
  auto& platform = vortex::SimPlatform::instance();
  platform.reset();
  std::optional<Trace> trace;
  if (chronological) {
    trace.emplace(std::cout);
  } else {
    std::cout << "phase,client,index,kind,tag,address,offset,length,submitted,admitted,"
                 "retired,received,status,bytes\n";
  }
  for (size_t phase = 0; phase < workload.programs.size(); ++phase) {
    auto& program = workload.programs[phase];
    program.deadline -= platform.cycles();
    auto result = execute(stack, program, [&](const GuardSample& sample) {
      if (trace) {
        (*trace)(sample.native);
      }
    });
    std::cerr << "phase=" << phase << " begin=" << platform.cycles() - result.elapsed
              << " elapsed=" << result.elapsed << '\n';
    if (!trace) {
      for (size_t c = 0; c < result.clients.size(); ++c) {
        const auto& transfers = result.clients[c].transfers;
        for (size_t i = 0; i < transfers.size(); ++i) {
          write_result(std::cout, workload.commands.layout(), program.clients[c].transfers[i],
                       transfers[i], phase, c, i);
        }
      }
    }
  }
  const auto& view = stack.controller().view();
  if (trace) {
    trace->finish(view.controller());
  }
  bool success = summarize(view);
  if (!std::cout.flush() || !std::cerr.flush()) {
    throw std::runtime_error("guard replay output failed");
  }
  return success ? 0 : 2;
}

} // namespace

int main(int argc, char* argv[]) {
  if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--trace")) {
    std::cerr << "usage: guard_replay [--trace] < commands > results.csv\n";
    return 1;
  }
  try {
    return run(argc == 2);
  } catch (const std::exception& error) {
    std::cerr << "guard_replay: " << error.what() << '\n';
    return 1;
  }
}

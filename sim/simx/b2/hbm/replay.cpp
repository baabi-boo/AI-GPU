// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"
#include "commands.h"

#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {

using namespace vortex::b2;
using namespace vortex::b2::hbm;

class Workload {
public:
  explicit Workload(std::istream& input)
      : commands(input) {
    for (auto name = commands.next(); !name.empty(); name = commands.next()) {
      add(name);
    }
    if (fence_ || traffic.submissions.empty()) {
      commands.fields.fail("missing transfer");
    }
    traffic.deadline = commands.deadline();
    traffic.validate(commands.layout());
  }

  Commands commands;
  Traffic traffic;

private:
  void add(std::string_view name) {
    if (name == "pause") {
      traffic.pauses.push_back({commands.fields.number<uint64_t>(), commands.fields.number<uint64_t>()});
    } else if (name == "fence") {
      if (fence_ || traffic.submissions.empty()) {
        commands.fields.fail("empty fence group");
      }
      fence_ = true;
    } else if (name == "read" || name == "write") {
      Submission transfer;
      transfer.release = commands.fields.number<uint64_t>();
      transfer.request.tag = commands.fields.number<uint32_t>();
      transfer.request.address = commands.address();
      transfer.request.write = name == "write";
      if (transfer.request.write) {
        transfer.request.data = commands.fields.bytes<Beat>();
      }
      transfer.fence_before = fence_;
      traffic.submissions.push_back(transfer);
      fence_ = false;
    } else {
      commands.fields.fail("unknown command");
    }
  }

  bool fence_ = false;
};

void responses(std::ostream& output, const Report& report) {
  output << "index,tag,write,sent,admitted,retired,received,status,bytes\n";
  size_t index = 0;
  for (const auto& life : report.transfers) {
    const auto& response = life.response;
    output << index++ << ',' << response.tag << ',' << response.write << ','
           << life.sent << ',' << life.admitted << ',' << life.retired << ',' << life.received
           << ',' << (response.error ? "error" : response.corrected ? "corrected" : "ok")
           << ',' << hex_bytes(response.data) << '\n';
  }
}

bool summarize(std::ostream& output, const Report& report, const Stack& stack) {
  output << "cycles=" << report.elapsed << " requests=" << report.transfers.size()
         << " reordered=" << report.reordered << " peak=" << report.peak_outstanding
         << " ingress_stalls=" << report.ingress_stalls << " sink_stalls=" << report.sink_stalls
         << " fence_stalls=" << report.fence_stalls << " corrected=" << report.corrected
         << " failed=" << report.failed << '\n';
  auto& model = stack.controller().view();
  output << "duplicate_stalls=" << model.stats().duplicates
         << " response_stalls=" << model.stats().response_stalls << '\n';
  bool success = !report.failed;
  for (uint32_t c = 0; c < model.layout().geometry().channels; ++c) {
    auto& queue = model.command_stats(c);
    auto& medium = stack.backing(c).view();
    output << "channel=" << c << " delivered=" << model.port_stats(c).delivered
           << " activations=" << queue.commands[static_cast<unsigned>(Operation::activate)]
           << " precharges=" << queue.commands[static_cast<unsigned>(Operation::precharge)]
           << " refreshes=" << queue.commands[static_cast<unsigned>(Operation::refresh)]
           << " stalls=" << queue.stalled_commands << " max_queued_cycles=" << queue.max_latency
           << " service_reorders=" << medium.stats().reordered
           << " populated=" << medium.populated() << " overdue=" << model.refresh_overdue(c)
           << " protocol_fault=" << model.protocol_fault(c) << '\n';
    success = success && !model.fault(c);
  }
  return success;
}

int execute(bool chronological) {
  Workload workload(std::cin);
  Session session;
  Stack stack("hbm", workload.commands.config());
  vortex::SimPlatform::instance().reset();
  std::optional<Trace> trace;
  if (chronological) {
    trace.emplace(std::cout);
  }
  auto report = simulate(stack, workload.traffic, [&](const Sample& sample) {
    if (trace) {
      (*trace)(sample);
    }
  });
  if (trace) {
    trace->finish(stack.controller());
  } else {
    responses(std::cout, report);
  }
  bool passed = summarize(std::cerr, report, stack);
  if (!std::cout.flush() || !std::cerr.flush()) {
    throw std::runtime_error("HBM replay output failed");
  }
  return passed ? 0 : 2;
}

} // namespace

int main(int argc, char* argv[]) {
  if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--trace")) {
    std::cerr << "usage: hbm_replay [--trace] < commands > results.csv\n";
    return 1;
  }
  try {
    return execute(argc == 2);
  } catch (const std::exception& error) {
    std::cerr << "hbm_replay: " << error.what() << '\n';
    return 1;
  }
}

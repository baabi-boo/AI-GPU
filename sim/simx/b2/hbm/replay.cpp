// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"
#include "b2/records.h"
#include "b2/secded.h"

#include <iostream>
#include <memory>
#include <stdexcept>
#include <string_view>

namespace {

using namespace vortex::b2;
using namespace vortex::b2::hbm;

class Workload {
public:
  explicit Workload(std::istream& input)
      : records_(input) {
    size_t count = 0;
    while (records_.next()) {
      if (++count > 1048576) {
        records_.fail("too many commands");
      }
      auto name = records_.field();
      if (name == "layout") {
        if (count != 1) {
          records_.fail("layout must be the first command");
        }
        geometry();
      } else if (name == "service") {
        if (service_) {
          records_.fail("repeated service configuration");
        }
        timing();
        service_ = true;
      } else if (name == "deadline") {
        if (deadline_) {
          records_.fail("repeated deadline");
        }
        traffic.deadline = records_.number<uint64_t>();
        deadline_ = true;
      } else {
        add(name);
      }
    }
    if (fence_ || traffic.submissions.empty()) {
      records_.fail("missing transfer");
    }
    traffic.validate(layout_);
  }

  StackConfig config;
  Traffic traffic;

private:
  void geometry() {
    auto& g = config.geometry;
    g.channels = records_.number<uint32_t>();
    g.banks = records_.number<uint32_t>();
    g.groups = records_.number<uint32_t>();
    g.slots = records_.number<uint32_t>();
    g.row_bits = records_.number<uint32_t>();
    g.column_bits = records_.number<uint32_t>();
    g.generation_bits = records_.number<uint32_t>();
    g.tag_bits = records_.number<uint32_t>();
    layout_ = Layout(g);
    config.timing.validate(g.banks);
  }

  void timing() {
    auto& timing = config.service;
    timing.read = records_.number<uint32_t>();
    timing.write = records_.number<uint32_t>();
    timing.column_gap = records_.number<uint32_t>();
    timing.pending = records_.number<uint32_t>();
    timing.capacity = records_.number<uint32_t>();
    config.depth = channel_capacity(records_.number<uint32_t>());
    auto zero_fill = records_.number<uint32_t>();
    if (zero_fill > 1) {
      records_.fail("zero-fill flag must be 0 or 1");
    }
    timing.zero_fill = zero_fill != 0;
    timing.validate();
  }

  uint64_t address() {
    return layout_.from_bytes(records_.number<uint64_t>());
  }

  void inject() {
    Fault fault{};
    fault.address = address();
    fault.skip = records_.number<uint64_t>();
    auto mode = records_.field();
    if (mode == "read") {
      fault.kind = Injection::read_error;
    } else if (mode == "write") {
      fault.kind = Injection::write_error;
    } else if (mode == "transient" || mode == "stored") {
      fault.kind = mode == "stored" ? Injection::cell_upset : Injection::read_upset;
      fault.flips = records_.bytes<Codeword>();
    } else {
      records_.fail("invalid fault kind");
    }
    config.faults.push_back(fault);
  }

  void add(std::string_view name) {
    if (name == "pause") {
      traffic.pauses.push_back({records_.number<uint64_t>(), records_.number<uint64_t>()});
    } else if (name == "fence") {
      if (fence_ || traffic.submissions.empty()) {
        records_.fail("empty fence group");
      }
      fence_ = true;
    } else if (name == "image" || name == "code") {
      auto beat = address();
      auto data = name == "image" ? encode(records_.bytes<Beat>()) : records_.bytes<Codeword>();
      config.image.push_back({beat, data});
    } else if (name == "fault") {
      inject();
    } else if (name == "read" || name == "write") {
      Submission transfer;
      transfer.release = records_.number<uint64_t>();
      transfer.request.tag = records_.number<uint32_t>();
      transfer.request.address = address();
      transfer.request.write = name == "write";
      if (transfer.request.write) {
        transfer.request.data = records_.bytes<Beat>();
      }
      transfer.fence_before = fence_;
      traffic.submissions.push_back(transfer);
      fence_ = false;
    } else {
      records_.fail("unknown command");
    }
  }

  Records records_;
  Layout layout_;
  bool fence_ = false;
  bool service_ = false;
  bool deadline_ = false;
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

struct Session {
  Session() {
    if (!vortex::SimPlatform::instance().initialize()) {
      throw std::runtime_error("could not start simulation");
    }
  }

  ~Session() {
    vortex::SimPlatform::instance().finalize();
  }
};

int execute(bool chronological) {
  Workload workload(std::cin);
  Session session;
  Stack stack("hbm", workload.config);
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

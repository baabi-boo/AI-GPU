// SPDX-License-Identifier: Apache-2.0
#include "run.h"
#include "session.h"
#include "b2/records.h"

#include <initializer_list>
#include <iostream>
#include <string_view>

namespace {

using namespace vortex::b2;
using namespace vortex::b2::noc;

template <typename T>
T select(Records& input, std::initializer_list<std::string_view> names) {
  auto text = input.field();
  unsigned index = 0;
  for (auto name : names) {
    if (text == name) {
      return static_cast<T>(index);
    }
    ++index;
  }
  input.fail("unknown collective choice " + std::string(text));
}

struct Work {
  Geometry geometry;
  TreeTiming timing;
  TreeBatch batch;
  std::array<std::optional<Block>, collective_groups> expected;

  explicit Work(std::istream& stream) {
    Records input(stream);
    if (!input.next() || input.field() != "forest") {
      input.fail("first record must specify forest geometry and timing");
    }
    auto width = input.number<uint32_t>();
    auto height = input.number<uint32_t>();
    geometry = Geometry(width, height);
    timing.capacity = input.number<uint32_t>();
    timing.latency = input.number<uint32_t>();
    timing.die = select<bool>(input, {"0", "1"});
    timing.validate();
    batch.timeout = input.number<uint16_t>();
    batch.deadline = input.number<uint32_t>();
    input.finish();
    uint8_t seen = 0;
    while (input.next()) {
      if (input.field() != "group") {
        input.fail("expected group");
      }
      auto group = input.number<uint8_t>();
      if (group >= collective_groups || (seen & (1u << group))) {
        input.fail("duplicate or unavailable group");
      }
      seen |= 1u << group;
      auto& call = batch.tasks.emplace_back();
      call.group = group;
      call.op = select<Collective>(input, {"allreduce", "broadcast", "scatter", "barrier"});
      call.type = select<LaneType>(input, {"i32", "i64", "fp32", "fp16", "bf16"});
      call.reduction = select<Reduction>(input, {"add", "min", "max", "xor"});
      call.root = input.number<uint8_t>();
      call.radix = input.number<uint8_t>();
      call.participants = input.number<uint16_t>();
      call.slice = input.number<uint8_t>();
      input.finish();
      if (call.op != Collective::reduce_scatter && call.slice) {
        input.fail("slice must be zero outside a scatter");
      }
      Fanout tree(geometry, call, batch.timeout);
      if (call.op != Collective::barrier) {
        contributions(input, tree, call);
      }
      if (!input.next() || input.field() != "check") {
        input.fail("expected result check");
      }
      auto mode = input.field();
      if (mode == "bytes") {
        expected[group] = input.bytes<Block>();
      } else if (mode != "none") {
        input.fail("expected bytes or none");
      }
      input.finish();
    }
    if (!seen || !batch.deadline) {
      input.fail("a group and positive deadline are required");
    }
  }

private:
  void contributions(Records& input, const Fanout& tree, Invocation& call) const {
    uint16_t remaining = 0;
    for (uint32_t n = 0; n < geometry.size(); ++n) {
      if (tree.contributes(n)) {
        remaining |= 1u << n;
      }
    }
    while (remaining) {
      if (!input.next() || input.field() != "site") {
        input.fail("missing collective contribution");
      }
      auto site = input.number<uint8_t>();
      if (site >= geometry.size() || !(remaining & (1u << site))) {
        input.fail("duplicate or unexpected collective contribution");
      }
      remaining &= ~(1u << site);
      call.input[site] = input.bytes<Block>();
      input.finish();
    }
  }
};

void transfer(uint64_t cycle, const Distribution& event) {
  auto& item = event.data;
  std::cout << cycle << ',' << event.node << ',' << event.recipients
            << ",0x" << std::hex << item.header.body() << std::dec
            << ',' << unsigned(item.header.parity) << ',' << unsigned(item.parity)
            << ',' << hex_bytes(item.payload) << '\n';
  if (!std::cout) {
    throw std::runtime_error("collective trace write failed");
  }
}

int execute(bool trace) {
  Work work(std::cin);
  SimulationSession session;
  Forest forest("collective", work.geometry, work.timing);
  vortex::SimPlatform::instance().reset();
  DistributionObserver observer;
  if (trace) {
    std::cout << "cycle,source,targets,header,header_ecc,data_ecc,payload\n";
    observer = transfer;
  } else {
    std::cout << "group,root,root_cycle,done_cycle,completed,expired,check,payload\n";
  }
  auto result = run(forest, work.batch, observer);
  bool success = true;
  for (const auto& call : work.batch.tasks) {
    auto& group = result.groups[call.group];
    auto& expected = work.expected[call.group];
    const auto& bytes = group.result->payload;
    bool matched = !expected || *expected == bytes;
    const char* verdict = expected ? (matched ? "match" : "mismatch") : "unchecked";
    if (trace) {
      std::cerr << "group=" << unsigned(call.group) << " expired=" << group.expired
                << " check=" << verdict << '\n';
    } else {
      std::cout << unsigned(call.group) << ',' << unsigned(call.root) << ',' << group.root_cycle
                << ',' << group.last_done << ',' << group.completed << ',' << group.expired
                << ',' << verdict << ',' << hex_bytes(bytes) << '\n';
    }
    success &= matched && !group.expired;
  }
  std::cerr << "cycles=" << result.elapsed << " transfers=" << result.transfers
            << " copies=" << result.copies << " posting_stalls=" << result.posting_stalls
            << " endpoint_stalls=" << result.endpoint_stalls
            << " blocked_sources=" << result.blocked_sources << " success=" << success << '\n';
  if (!std::cout.flush() || !std::cerr.flush()) {
    throw std::runtime_error("collective output failed");
  }
  return success ? 0 : 2;
}

} // namespace

int main(int argc, char** argv) {
  if (argc > 2 || (argc == 2 && std::string_view(argv[1]) != "--trace")) {
    std::cerr << "usage: collective_replay [--trace] < batch\n";
    return 1;
  }
  try {
    return execute(argc == 2);
  } catch (const std::exception& error) {
    std::cerr << "collective_replay: " << error.what() << '\n';
    return 1;
  }
}

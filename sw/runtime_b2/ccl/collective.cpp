// SPDX-License-Identifier: Apache-2.0
#include "binding.hpp"

namespace aigpu::b2 {
namespace {

using namespace collective_detail;

template <typename Schedule>
void execute_host(Arguments& args, const Schedule& plan, const std::vector<Pair>& pairs,
                  bool collect_stats) {
  std::vector<ccl::Bytes> inputs(pairs.size());
  std::vector<ccl::Bytes> outputs(pairs.size());
  std::vector<ccl::Binding> bindings;
  bindings.reserve(pairs.size());
  for (Rank rank = 0; rank < pairs.size(); ++rank) {
    const auto& pair = pairs[rank];
    bindings.push_back({pair.input.input(args, inputs[rank]), pair.output.output(args, outputs[rank])});
  }
  auto stats = ccl::execute(plan, bindings);
  for (Rank rank = 0; rank < pairs.size(); ++rank) {
    pairs[rank].output.commit(args, outputs[rank]);
  }
  if (collect_stats) {
    report(args.write(args.count() - 1), stats);
  }
}

template <typename Schedule, typename ArgumentsByRank>
Command bind_command(Schedule plan, const ArgumentsByRank& tensors, Buffer record) {
  const auto& layout = plan.layout();
  require(layout.ranks() == tensors.size(), Code::invalid_argument,
          "collective requires one binding per rank");
  std::vector<Pair> pairs;
  std::vector<Use> uses;
  pairs.reserve(layout.ranks());
  for (Rank rank = 0; rank < layout.ranks(); ++rank) {
    pairs.push_back(bind_rank(plan, rank, tensors[rank], uses));
  }
  const bool collect_stats = record.size() != 0;
  if (collect_stats) {
    require(record.size() == CollectiveStats::bytes, Code::invalid_argument,
            "collective statistics buffer must hold exactly one record");
    uses.push_back({std::move(record), Mode::write});
  }
  std::string label = std::string("aigpuCCL host ") + name(layout.request().operation);
  auto work = [plan = std::move(plan), pairs = std::move(pairs), collect_stats](Arguments& args) {
    try {
      execute_host(args, plan, pairs, collect_stats);
    } catch (const ccl::Error& error) {
      throw Error(collective_status(error.code()), error.what());
    }
  };
  return detail::Access::command(Kind::host, std::move(label), std::move(uses),
                                 std::move(work), detail::AliasPolicy::snapshot_inputs);
}

} // namespace

CollectiveStats CollectiveStats::read(const std::vector<std::uint8_t>& record) {
  require(record.size() == bytes, Code::invalid_argument, "incorrect collective stats length");
  const auto* data = record.data();
  return {load_field(data), load_field(data + 8), load_field(data + 16), load_field(data + 24)};
}

Command collective(ccl::Plan plan, std::vector<RankBuffers> buffers, Buffer statistics) {
  return bind_command(std::move(plan), buffers, std::move(statistics));
}

Command collective(ccl::TensorPlan plan, std::vector<RankBuffers> buffers, Buffer statistics) {
  return bind_command(std::move(plan), buffers, std::move(statistics));
}

Command collective_views(ccl::TensorPlan plan, std::vector<RankTensors> tensors, Buffer statistics) {
  return bind_command(std::move(plan), tensors, std::move(statistics));
}

} // namespace aigpu::b2

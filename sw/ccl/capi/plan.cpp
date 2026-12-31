// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstdio>

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

namespace {

Options options(const aigpuCclOptions* config) {
  if (!config) {
    return {};
  }
  const auto& value = required(config);
  require(value.struct_size == sizeof(value) && !value.reserved, Code::invalid_argument,
          "unsupported collective options structure");
  return {checked(value.algorithm, Algorithm::pairwise), value.packet_bytes, value.segment_limit,
          value.transfer_limit, value.rank_bytes, value.total_bytes};
}

TensorRequest make_request(const aigpuCclRequest& args, Rank ranks) {
  require(args.struct_size == sizeof(args), Code::invalid_argument,
          "unsupported collective request structure");
  require(args.dimensions > 0 && args.dimensions <= max_dimensions, Code::invalid_shape,
          "invalid tensor rank");
  for (size_t i = args.dimensions; i < max_dimensions; ++i) {
    require(!args.shape[i], Code::invalid_shape, "unexpected values outside active dimensions");
  }
  const auto operation = checked(args.operation, Operation::send_receive);
  const auto expected = operation == Operation::all_to_all ? ranks * ranks : ranks;
  require(!args.length_count || args.length_count == expected, Code::invalid_shape,
          "incorrect collective partition vector size");
  auto shape = sequence(args.shape, args.dimensions, max_dimensions);
  auto lengths = sequence(args.lengths, args.length_count, expected);
  return {operation, checked(args.type, Type::i8), std::move(shape), args.axis, std::move(lengths),
          checked(args.reduction, Reduction::mean), checked(args.overflow, Overflow::reject),
          args.root, args.destination};
}

aigpuCclEstimate estimate(const Estimate& value) {
  return {value.rounds, value.transfers, value.segments, value.workspace_bytes,
          value.largest_workspace_bytes, value.payload_bytes, value.routed_bytes, value.estimated_ns};
}

aigpuCclTensorInfo tensor_info(const TensorLayout& side) {
  aigpuCclTensorInfo info{};
  info.dimensions = static_cast<uint32_t>(side.shape().size());
  info.contiguous = side.contiguous();
  std::copy(side.shape().begin(), side.shape().end(), info.shape);
  info.bytes = side.bytes();
  info.row_stride = side.stride_bytes();
  info.regions = side.regions().size();
  return info;
}

} // namespace

aigpuCclStatus aigpuCclDefaultOptions(aigpuCclOptions* output) {
  return protect([&] {
    const Options defaults;
    required(output) = {sizeof(*output), static_cast<uint32_t>(defaults.algorithm), 0,
                        defaults.packet_bytes, defaults.segment_limit, defaults.transfer_limit,
                        defaults.rank_bytes, defaults.total_bytes};
  });
}

aigpuCclStatus aigpuCclCompile(aigpuCclTopology topology, const aigpuCclRequest* request,
                              const aigpuCclOptions* config, aigpuCclPlan* plan) {
  return protect([&] {
    auto& result = required(plan);
    const auto network = lookup<Topology>(topology);
    auto operation = make_request(required(request), network.size());
    auto compiled = TensorPlan::compile(network, std::move(operation), options(config));
    result = publish(std::move(compiled));
  });
}

aigpuCclStatus aigpuCclGetPlan(aigpuCclPlan plan, aigpuCclPlanInfo* info) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& request = source.layout().request();
    required(info) = {
      source.layout().ranks(), static_cast<uint32_t>(source.candidates().size()),
      static_cast<uint32_t>(source.algorithm()), static_cast<uint32_t>(request.operation),
      static_cast<uint32_t>(request.type), static_cast<uint32_t>(request.reduction),
      static_cast<uint32_t>(request.overflow), static_cast<uint32_t>(source.links().size()),
      estimate(source.estimate())
    };
  });
}

aigpuCclStatus aigpuCclGetRankInfo(aigpuCclPlan handle, uint32_t rank, aigpuCclRankInfo* info) {
  return protect([&] {
    auto tensor = lookup<TensorPlan>(handle);
    const auto& stats = tensor.plan().local(rank).stats;
    required(info) = {tensor_info(tensor.input(rank)), tensor_info(tensor.output(rank)),
                      stats.workspace_bytes, stats.sends, stats.receives, stats.combines,
                      stats.sent_bytes, stats.received_bytes};
  });
}

aigpuCclStatus aigpuCclGetCandidate(aigpuCclPlan plan, size_t index, aigpuCclCandidate* candidate) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& choice = at(source.candidates(), index);
    aigpuCclCandidate result{};
    result.algorithm = static_cast<uint32_t>(choice.algorithm);
    result.feasible = choice.feasible();
    result.estimate = estimate(choice.estimate);
    std::snprintf(result.rejection, sizeof(result.rejection), "%s", choice.rejection.c_str());
    required(candidate) = result;
  });
}

aigpuCclStatus aigpuCclGetLinkStats(aigpuCclPlan plan, size_t index, aigpuCclLinkStats* stats) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& link = at(source.links(), index);
    required(stats) = {link.transfers, link.bytes, link.busy_ns};
  });
}

aigpuCclStatus aigpuCclGetRoute(aigpuCclPlan plan, uint32_t source, uint32_t destination,
                               aigpuCclRoute* route) {
  return with_plan(plan, [&](const Plan& compiled) {
    const auto& path = compiled.routes().get(source, destination);
    detail::invariant(path.links.size() < max_ranks, "route has too many hops");
    aigpuCclRoute result{};
    result.latency_ns = path.latency_ns;
    result.estimated_ns = path.estimated_ns;
    result.bottleneck_bytes_per_us = path.bottleneck_bytes_per_us;
    result.hops = static_cast<uint32_t>(path.links.size());
    std::copy(path.links.begin(), path.links.end(), result.links);
    required(route) = result;
  });
}

aigpuCclStatus aigpuCclGetRound(aigpuCclPlan plan, size_t index, aigpuCclRound* round) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& item = at(source.rounds(), index);
    required(round) = {item.first, item.count, item.payload_bytes, item.estimated_ns};
  });
}

aigpuCclStatus aigpuCclGetSegment(aigpuCclPlan plan, size_t index, aigpuCclSegment* segment) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& item = at(source.segments(), index);
    const auto& block = item.extent;
    required(segment) = {block.source, block.destination, block.input_offset, block.output_offset,
                         block.elements, item.block, item.stripe, item.wire_bytes};
  });
}

aigpuCclStatus aigpuCclGetTransfer(aigpuCclPlan plan, size_t index, aigpuCclTransfer* transfer) {
  return with_plan(plan, [&](const Plan& source) {
    const auto& item = at(source.transfers(), index);
    required(transfer) = {item.round, item.segment, item.source, item.destination,
                          static_cast<uint32_t>(item.action)};
  });
}

aigpuCclStatus aigpuCclVerify(aigpuCclPlan plan) {
  return with_plan(plan, [](const Plan& source) { source.verify(); });
}

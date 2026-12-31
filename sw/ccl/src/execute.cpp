// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/tensor.hpp>
#include "common.hpp"

#include <cstring>

namespace aigpu::ccl {
namespace {

struct Interval {
  std::uintptr_t start;
  std::uintptr_t end;
};

std::vector<Input> validate(const Layout& layout, const std::vector<Binding>& bindings) {
  detail::require(bindings.size() == layout.ranks(), Code::invalid_shape,
                  "one binding per collective rank is required");
  std::vector<Interval> outputs;
  std::vector<Input> inputs;
  inputs.reserve(bindings.size());
  for (Rank rank = 0; rank < layout.ranks(); ++rank) {
    const auto input = bindings[rank].input;
    const auto output = bindings[rank].output;
    const auto& extent = layout.at(rank);
    detail::require(input.bytes == extent.input_bytes && output.bytes == extent.output_bytes,
                    Code::invalid_shape, "rank input or output extent mismatch");
    detail::end_address(input.data, input.bytes);
    const auto end = detail::end_address(output.data, output.bytes);
    if (output.bytes) {
      outputs.push_back({reinterpret_cast<std::uintptr_t>(output.data), end});
    }
    inputs.push_back(input);
  }
  std::sort(outputs.begin(), outputs.end(), [](const Interval& left, const Interval& right) {
    return left.start < right.start;
  });
  for (std::size_t i = 1; i < outputs.size(); ++i) {
    detail::require(outputs[i - 1].end <= outputs[i].start, Code::invalid_argument,
                    "collective output spans overlap");
  }
  return inputs;
}

const Plan& schedule(const Plan& plan) {
  return plan;
}

const Plan& schedule(const TensorPlan& plan) {
  return plan.plan();
}

template <typename Schedule>
std::vector<Result> run(const Schedule& program, const std::vector<Input>& inputs, Statistics& stats) {
  const auto& plan = schedule(program);
  const auto ranks = plan.layout().ranks();
  std::vector<Participant> participants;
  participants.reserve(ranks);
  for (Rank rank = 0; rank < ranks; ++rank) {
    participants.push_back(Participant::begin(program, rank, inputs[rank]));
  }
  for (std::size_t event = 0; event < plan.transfers().size(); ++event) {
    const auto& transfer = plan.transfers()[event];
    const auto message = participants[transfer.source].send(event);
    participants[transfer.destination].receive(event, message);
    ++stats.transfers;
    stats.payload_bytes = detail::add<std::uint64_t>(stats.payload_bytes, message.bytes);
    if (transfer.action == Action::combine) {
      const auto elements = plan.segments()[transfer.segment].extent.elements;
      stats.combined_elements = detail::add(stats.combined_elements, elements);
    }
  }
  std::vector<Result> results;
  results.reserve(ranks);
  for (auto& participant : participants) {
    results.push_back(participant.finish());
    stats.saturated_elements = detail::add(stats.saturated_elements, results.back().saturated);
  }
  detail::invariant(stats.transfers == plan.estimate().transfers
                    && stats.payload_bytes == plan.estimate().payload_bytes,
                    "execution differs from planned traffic");
  return results;
}

template <typename Schedule>
Statistics publish(const Schedule& plan, std::vector<Binding> bindings) {
  const auto inputs = validate(plan.layout(), bindings);
  Statistics stats;
  const auto results = run(plan, inputs, stats);
  for (Rank rank = 0; rank < results.size(); ++rank) {
    const auto& bytes = results[rank].bytes;
    if (!bytes.empty()) {
      std::memcpy(bindings[rank].output.data, bytes.data(), bytes.size());
    }
  }
  return stats;
}

template <typename Schedule>
std::vector<Result> collect(const Schedule& plan, const std::vector<Bytes>& inputs) {
  detail::require(inputs.size() == plan.layout().ranks(), Code::invalid_shape,
                  "one input per collective rank is required");
  std::vector<Input> views;
  views.reserve(inputs.size());
  for (const auto& input : inputs) {
    views.push_back({input.data(), input.size()});
  }
  Statistics stats;
  return run(plan, views, stats);
}

} // namespace

Statistics execute(const Plan& plan, const std::vector<Binding>& bindings) {
  return publish(plan, bindings);
}

Statistics execute(const TensorPlan& plan, const std::vector<Binding>& bindings) {
  return publish(plan, bindings);
}

std::vector<Result> execute(const Plan& plan, const std::vector<Bytes>& inputs) {
  return collect(plan, inputs);
}

std::vector<Result> execute(const TensorPlan& plan, const std::vector<Bytes>& inputs) {
  return collect(plan, inputs);
}

} // namespace aigpu::ccl

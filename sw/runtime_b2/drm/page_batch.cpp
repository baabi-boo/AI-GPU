// SPDX-License-Identifier: Apache-2.0
#include "page_move.hpp"
#include "../src/graph_internal.hpp"

namespace aigpu::b2::drm {
namespace {

void append(impl::PageSchedule& schedule, Program program) {
  auto next = program.cost();
  auto& cost = schedule.cost;
  cost.lanes |= next.lanes;
  cost.commands += next.commands;
  cost.submissions += next.submissions;
  cost.wire_bytes += next.wire_bytes;
  cost.padded_bytes += next.padded_bytes;
  cost.read_bytes += next.read_bytes;
  cost.written_bytes += next.written_bytes;
  schedule.programs.push_back(std::move(program));
}

} // namespace

PageBatches PageMove::batches(std::uint32_t lane, std::uint32_t packets) const {
  const auto& plan = *impl::valid(state_, "empty DRM paged move");
  impl::require(packets && packets <= DRM_AIGPU_QUEUE_MAX, Code::invalid_argument,
                "invalid DRM paged program length");
  auto result = std::make_shared<impl::PageSchedule>();
  result->lease = plan.lease;
  for (std::size_t first = 0; first < plan.packets.size(); first += packets) {
    auto count = std::min<std::size_t>(packets, plan.packets.size() - first);
    impl::Assembly recording;
    recording.lease = plan.lease;
    plan.emit(recording, lane, first, count);
    append(*result, Program(std::make_shared<impl::ProgramState>(recording)));
  }
  return PageBatches(std::move(result));
}

PageBatches::PageBatches(std::shared_ptr<const impl::PageSchedule> state)
  : state_(std::move(state)) {
}

std::size_t PageBatches::size() const {
  return impl::valid(state_, "empty DRM paged schedule")->programs.size();
}

Program PageBatches::program(std::size_t index) const {
  impl::require(index < size(), Code::out_of_range, "DRM paged program index out of range");
  return state_->programs[index];
}

Cost PageBatches::cost() const {
  return impl::valid(state_, "empty DRM paged schedule")->cost;
}

void BatchReport::check() const {
  impl::check(status, "execute DRM paged schedule");
}

BatchReport PageBatches::run(Budget per_program) const {
  const auto& schedule = *impl::valid(state_, "empty DRM paged schedule");
  impl::validate_budget(per_program);
  BatchReport result;
  result.programs = schedule.programs.size();
  result.reports.reserve(result.programs);
  impl::Lock lock(schedule.lease->mutex);
  for (const auto& program : schedule.programs) {
    auto report = impl::execute_locked(*impl::Access::state(program), per_program);
    result.retired += report.completed;
    result.service_count += report.faults;
    result.read_bytes += report.read_bytes;
    result.written_bytes += report.written_bytes;
    result.status = report.status;
    result.reports.push_back(std::move(report));
    if (result.status) {
      break;
    }
    ++result.complete;
  }
  return result;
}

std::vector<Node> PageBatches::append(Graph& graph, const Bridge& bridge, Budget per_program,
                                      const std::vector<Node>& after) const {
  const auto& schedule = *impl::valid(state_, "empty DRM paged schedule");
  impl::require(schedule.lease == impl::Access::state(bridge)->lease, Code::wrong_context,
                "paged DRM schedule belongs to another lease");
  impl::validate_budget(per_program);
  impl::require(size() <= detail::max_nodes - graph.size(), Code::out_of_range,
                "DRM paged schedule exceeds available graph nodes");
  std::vector<Node> nodes;
  nodes.reserve(size());
  auto dependencies = after;
  dependencies.reserve(1);
  for (const auto& program : schedule.programs) {
    auto node = graph.add(bridge.execute(program, per_program), dependencies);
    nodes.push_back(node);
    dependencies.assign(1, node);
  }
  return nodes;
}

Executable PageBatches::compile(const Bridge& bridge, Budget per_program) const {
  Graph graph;
  append(graph, bridge, per_program);
  return graph.instantiate();
}

} // namespace aigpu::b2::drm

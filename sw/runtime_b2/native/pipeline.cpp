// SPDX-License-Identifier: Apache-2.0
#include "workspace.hpp"

namespace aigpu::b2::native {
namespace impl {

PipelineState::PipelineState(std::vector<Scratch> slots, std::vector<Stage> stages)
    : stages(std::move(stages)) {
  require(!this->stages.empty(), Code::invalid_argument, "empty native pipeline");
  require(this->stages.size() <= Batch::max_launches,
          Code::out_of_range, "pipeline exceeds native batch limit");
  device = this->stages.front().kernel.module().device();
  for (const auto& stage : this->stages) {
    same_device(Access::state(device), Access::state(stage.kernel)->device);
    occupancy(device.capabilities(), stage.geometry);
    require(!stage.params.bytes().empty(), Code::invalid_argument, "empty pipeline parameters");
    for (const auto& binding : stage.params.bindings()) {
      same_device(Access::state(device), Access::state(binding.buffer)->device);
    }
  }
  workspace = plan_workspace(std::move(slots), this->stages);
}

} // namespace impl

namespace {

using impl::Access;
using impl::require;

void check_pool(const impl::PipelineState& state, const PagePool& pool) {
  impl::same_device(Access::state(state.device), Access::state(pool.device()));
  const auto options = pool.options();
  require(state.workspace.alignment <= options.page_bytes,
          Code::invalid_argument, "scratch alignment exceeds pool page size");
  require(state.workspace.bytes <= options.capacity,
          Code::out_of_memory, "scratch bytes exceed pool capacity");
}

std::vector<detail::DynamicUse> describe(const impl::PipelineState& state) {
  std::vector<detail::DynamicUse> uses;
  for (const auto& stage : state.stages) {
    for (const auto& binding : stage.params.bindings()) {
      uses.push_back({binding.buffer.size(), binding.mode, false});
    }
    for (const auto& scratch : stage.scratch) {
      const auto bytes = state.workspace.placements[scratch.slot].slot.bytes;
      uses.push_back({bytes, scratch.mode, false});
    }
  }
  return uses;
}

} // namespace

Pipeline::Pipeline(std::vector<Scratch> slots, std::vector<Stage> stages)
    : state_(std::make_shared<impl::PipelineState>(std::move(slots), std::move(stages))) {}

const impl::PipelineState& Pipeline::checked() const {
  return *Access::valid(state_, "empty native pipeline");
}

Device Pipeline::device() const {
  return checked().device;
}

Workspace Pipeline::workspace() const {
  return checked().workspace;
}

std::size_t Pipeline::size() const {
  return checked().stages.size();
}

Stage Pipeline::stage(std::size_t index) const {
  const auto& stages = checked().stages;
  require(index < stages.size(), Code::out_of_range, "unknown pipeline stage");
  return stages[index];
}

Batch Pipeline::bind(Buffer storage) const {
  const auto& state = checked();
  const auto& layout = state.workspace;
  impl::same_device(Access::state(state.device), Access::state(storage)->device);
  require(storage.address() % layout.alignment == 0, Code::invalid_argument,
          "unaligned native pipeline workspace");
  const auto arena = storage.slice(0, layout.bytes);
  std::vector<Launch> launches;
  launches.reserve(state.stages.size());
  for (const auto& stage : state.stages) {
    auto params = stage.params;
    for (const auto& binding : params.bindings()) {
      require(!binding.buffer.overlaps(arena), Code::invalid_argument,
              "pipeline scratch overlaps a permanent binding");
    }
    for (const auto& scratch : stage.scratch) {
      const auto& placement = layout.placements[scratch.slot];
      auto view = arena.slice(placement.offset, placement.slot.bytes);
      params.bind(scratch.offset, std::move(view), scratch.mode);
    }
    launches.emplace_back(stage.kernel, stage.geometry, std::move(params));
  }
  return Batch(std::move(launches));
}

Batch Pipeline::bind(const PagePool& pool) const {
  const auto& state = checked();
  check_pool(state, pool);
  return bind(pool.allocate(state.workspace.bytes));
}

Command Bridge::pipeline(Pipeline plan, PagePool pool) const {
  const auto& bridge = Access::bridge(*this);
  const auto& state = plan.checked();
  impl::same_device(Access::state(state.device), Access::state(bridge.queue)->device);
  check_pool(state, pool);
  auto resources = describe(state);
  auto run = [queue = bridge.queue, plan = std::move(plan), pool = std::move(pool)](Arguments&) {
    auto batch = plan.bind(pool);
    queue.batch(batch).wait();
  };
  return detail::Access::controlled(Kind::native_pipeline, "native pipeline", {}, std::move(run),
                                    {bridge.domain, true}, std::move(resources));
}

} // namespace aigpu::b2::native

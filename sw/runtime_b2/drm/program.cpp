// SPDX-License-Identifier: Apache-2.0
#include "program.hpp"

namespace aigpu::b2::drm {
namespace impl {

ProgramState::ProgramState(const Assembly& input)
  : lease(input.lease), bindings(input.bindings), guards(input.guards) {
  for (std::uint32_t i = 0; i < input.lanes.size(); ++i) {
    const auto& stream = input.lanes[i];
    if (!stream.empty()) {
      pack(i, stream);
    }
  }
  require(!lanes.empty(), Code::invalid_argument, "empty DRM program");
}

void ProgramState::pack(std::uint32_t index, const Instructions& instructions) {
  auto count = static_cast<std::uint32_t>(instructions.size());
  Lane lane{index, count, DRM_AIGPU_QUEUE_MIN, {}};
  while (lane.capacity < count) {
    lane.capacity *= 2;
  }
  lane.batches.emplace_back();
  for (const auto& instruction : instructions) {
    int status = ag_batch_push(&lane.batches.back(), &instruction);
    if (status == -ENOSPC) {
      lane.batches.emplace_back();
      status = ag_batch_push(&lane.batches.back(), &instruction);
    }
    check(status, "pack DRM submission");
  }
  for (const auto& batch : lane.batches) {
    ag_batch_cost measured{};
    check(ag_batch_measure(&batch, &measured), "measure DRM submission");
    cost.read_bytes += measured.read_bytes;
    cost.written_bytes += measured.written_bytes;
    cost.wire_bytes += measured.wire_bytes;
    cost.padded_bytes += measured.padded_bytes;
    cost.commands += batch.commands;
    ++cost.submissions;
  }
  cost.lanes |= 1ULL << index;
  lanes.push_back(std::move(lane));
}

void validate_budget(Budget budget) {
  require(budget.sweeps != 0, Code::invalid_argument, "missing DRM dispatch budget");
}

} // namespace impl

Program::Program(std::shared_ptr<const impl::ProgramState> state)
  : state_(std::move(state)) {
}

Cost Program::cost() const {
  return impl::Access::state(*this)->cost;
}

void Report::check() const {
  impl::check(status, "execute DRM program");
}

} // namespace aigpu::b2::drm

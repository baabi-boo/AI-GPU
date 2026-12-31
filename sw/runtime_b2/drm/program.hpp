// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "state.hpp"

#include <array>

namespace aigpu::b2::drm::impl {

using Instructions = std::vector<ag_instruction>;

struct Guard {
  std::shared_ptr<Object> object;
  std::uint64_t version;
};

struct Assembly {
  std::shared_ptr<LeaseState> lease;
  std::array<Instructions, DRM_AIGPU_QUEUE_LANES> lanes;
  std::vector<Region> bindings;
  std::vector<Guard> guards;

  void validate(const Region& region) const;
  void emit(std::uint32_t lane, const Instructions& instructions,
            std::initializer_list<Region> pinned);
};

struct Lane {
  std::uint32_t index;
  std::uint32_t commands;
  std::uint32_t capacity;
  std::vector<ag_batch> batches;
};

struct ProgramState {
  explicit ProgramState(const Assembly& input);
  std::shared_ptr<LeaseState> lease;
  std::vector<Region> bindings;
  std::vector<Guard> guards;
  std::vector<Lane> lanes;
  Cost cost;

private:
  void pack(std::uint32_t index, const Instructions& instructions);
};

Report execute_locked(const ProgramState& program, Budget budget);

} // namespace aigpu::b2::drm::impl

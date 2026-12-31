// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "heap.hpp"

namespace aigpu::b2::native::impl {

struct PipelineState {
  PipelineState(std::vector<Scratch> slots, std::vector<Stage> stages);

  Device device;
  std::vector<Stage> stages;
  Workspace workspace;
};

Workspace plan_workspace(std::vector<Scratch> slots, const std::vector<Stage>& stages);

} // namespace aigpu::b2::native::impl

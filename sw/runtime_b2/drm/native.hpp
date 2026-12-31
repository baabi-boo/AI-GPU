// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_native.hpp>
#include "state.hpp"
#include "../src/graph_internal.hpp"

namespace aigpu::b2::drm::impl {

struct NativeRouteState {
  Bridge driver;
  native::Bridge accelerator;
  b2::Buffer staging;
  Staging options;
};

struct Pair {
  Piece piece;
  Command read;
  Command write;
};

struct TransferState {
  TransferInfo info;
  std::vector<Pair> commands;

  TransferState(const NativeRouteState& route, Direction direction,
                const Region& storage, const native::Region& device);

private:
  void layout(const NativeRouteState& route, const Region& storage, const native::Region& device);
  void emit(const NativeRouteState& route, const Region& storage, const native::Region& device,
            std::size_t offset, native::Extent shape);
};

} // namespace aigpu::b2::drm::impl

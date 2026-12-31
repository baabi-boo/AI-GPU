// SPDX-License-Identifier: Apache-2.0
#include "native.hpp"

namespace aigpu::b2::drm {
namespace impl {

TransferState::TransferState(const NativeRouteState& route, Direction direction,
                             const Region& storage, const native::Region& device)
  : info{direction, 0, route.options.slot_bytes, route.options.slots, 0, 0} {
  require(storage.size() == device.bytes(), Code::invalid_argument,
          "DRM and native transfer sizes differ");
  require(storage.size() != 0, Code::invalid_argument, "empty DRM native transfer");
  layout(route, storage, device);
  require(info.bytes == storage.size(), Code::internal_error, "incomplete DRM native plan");
  info.pieces = commands.size();
  info.slots = std::min(info.slots, info.pieces);
}

// Prefer whole planes, then whole rows. Only split a row if even one
// row exceeds the scratch slot. The native Region has already checked
// every pitched extent against its allocation.
void TransferState::layout(const NativeRouteState& route, const Region& storage,
                           const native::Region& device) {
  const auto shape = device.extent();
  const auto pitches = device.pitches();
  const auto slot = info.slot_bytes;
  if (device.contiguous()) {
    while (info.bytes < device.bytes()) {
      const auto size = std::min(slot, device.bytes() - info.bytes);
      emit(route, storage, device, info.bytes, {size});
    }
    return;
  }
  const auto full_rows = slot / shape.width;
  const auto full_planes = full_rows / shape.rows;
  for (std::size_t z = 0; z < shape.slices;) {
    const auto plane = z * pitches.slice;
    if (full_planes) {
      auto count = std::min(full_planes, shape.slices - z);
      emit(route, storage, device, plane, {shape.width, shape.rows, count});
      z += count;
      continue;
    }
    for (std::size_t y = 0; y < shape.rows;) {
      const auto row = plane + y * pitches.row;
      if (full_rows) {
        auto count = std::min(full_rows, shape.rows - y);
        emit(route, storage, device, row, {shape.width, count, 1});
        y += count;
        continue;
      }
      for (std::size_t x = 0; x < shape.width;) {
        auto count = std::min(slot, shape.width - x);
        emit(route, storage, device, row + x, {count});
        x += count;
      }
      ++y;
    }
    ++z;
  }
}

void TransferState::emit(const NativeRouteState& route, const Region& storage,
                         const native::Region& device, std::size_t offset, native::Extent shape) {
  require(commands.size() < detail::max_nodes / 2, Code::out_of_range,
          "DRM staging plan exceeds graph node capacity");
  const auto& envelope = device.envelope();
  auto tail = envelope.slice(offset, envelope.size() - offset);
  native::Region view = shape.rows == 1 && shape.slices == 1
                      ? native::Region(tail.slice(0, shape.width))
                      : native::Region(tail, shape, device.pitches());
  const auto bytes = view.bytes();
  const auto origin = (commands.size() % info.slots) * info.slot_bytes;
  auto stage = route.staging.slice(origin, bytes);
  auto region = storage.slice(info.bytes, bytes);
  Piece piece{info.bytes, offset, origin, bytes, shape};
  if (info.direction == Direction::to_native) {
    commands.push_back({piece, route.driver.download(stage, region),
                        route.accelerator.upload(view, stage)});
  } else {
    commands.push_back({piece, route.accelerator.download(stage, view),
                        route.driver.upload(region, stage)});
  }
  info.bytes += bytes;
  if (!view.contiguous()) {
    ++info.native_rectangles;
  }
}

} // namespace impl

NativeRoute::NativeRoute(Bridge driver, native::Bridge accelerator, b2::Buffer staging,
                         Staging options) {
  impl::require(staging.active(), Code::invalid_handle, "invalid DRM staging buffer");
  impl::require(options.slots && options.slots <= staging.size(), Code::invalid_argument,
                "invalid DRM staging slot count");
  auto capacity = staging.size() / options.slots;
  if (!options.slot_bytes) {
    options.slot_bytes = capacity;
  }
  impl::require(options.slot_bytes <= capacity, Code::out_of_range, "DRM staging slots exceed buffer");
  const auto& pool = detail::Access::owner(staging)->pool;
  auto barrier = accelerator.barrier();
  const auto& domain = detail::Access::definition(barrier)->domain;
  impl::require(domain.owner && domain.owner->pool == pool
                && impl::Access::state(driver)->ordering->pool == pool, Code::wrong_context,
                "DRM staging and both bridges must share one host context");
  impl::NativeRouteState state{std::move(driver), std::move(accelerator), std::move(staging), options};
  state_ = std::make_shared<impl::NativeRouteState>(std::move(state));
}

StagedTransfer NativeRoute::send(native::Region destination, Region source) const {
  const auto& route = *impl::valid(state_, "empty DRM native route");
  return StagedTransfer(std::make_shared<impl::TransferState>(route, Direction::to_native,
                                                            source, destination));
}

StagedTransfer NativeRoute::receive(Region destination, native::Region source) const {
  const auto& route = *impl::valid(state_, "empty DRM native route");
  return StagedTransfer(std::make_shared<impl::TransferState>(route, Direction::from_native,
                                                            destination, source));
}

} // namespace aigpu::b2::drm

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_program.hpp>
#include <aigpu/graph.hpp>
#include <aigpu/native.hpp>

namespace aigpu::b2::drm {

namespace impl {
struct NativeRouteState;
struct TransferState;
}

enum class Direction : std::uint8_t { to_native, from_native };

struct Staging {
  std::size_t slots = 2;
  /// Zero uses the largest equal slots fitting the supplied buffer.
  std::size_t slot_bytes = 0;
};

/// Byte offsets are relative to each supplied operand's origin. The
/// driver operand is packed. The native rectangle can be pitched.
struct Piece {
  std::size_t driver_offset;
  std::size_t native_offset;
  std::size_t staging_offset;
  std::size_t bytes;
  native::Extent extent;
};

struct TransferInfo {
  Direction direction;
  std::size_t bytes;
  std::size_t slot_bytes;
  std::size_t slots;
  std::size_t pieces;
  std::size_t native_rectangles;
};

struct TransferNodes {
  std::vector<Node> reads;
  std::vector<Node> writes;
  Node completion;
};

/// Each piece pairs a source download with a destination upload.
/// The graph orders each endpoint and guards reuse of staging slots.
/// This type never creates or opens a dispatcher device.
class StagedTransfer final {
public:
  TransferInfo info() const;
  Piece piece(std::size_t index) const;
  TransferNodes append(Graph& graph, const std::vector<Node>& after = {}) const;
  Executable compile() const;

private:
  friend class NativeRoute;
  explicit StagedTransfer(std::shared_ptr<const impl::TransferState> state);
  std::shared_ptr<const impl::TransferState> state_;
};

/// Connect two existing ordering domains using an explicit pool
/// allocation. Keep unrelated writers out of all three operands.
class NativeRoute final {
public:
  NativeRoute(Bridge driver, native::Bridge accelerator, b2::Buffer staging,
              Staging options = {});
  StagedTransfer send(native::Region destination, Region source) const;
  StagedTransfer receive(Region destination, native::Region source) const;

private:
  std::shared_ptr<const impl::NativeRouteState> state_;
};

} // namespace aigpu::b2::drm

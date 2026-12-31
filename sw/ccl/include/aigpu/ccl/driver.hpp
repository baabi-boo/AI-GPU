// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/transport.hpp>

namespace aigpu::ccl::transport {

/// A synchronous rank-local participant. The communicator owns plan
/// agreement and transport. All callbacks run on the entering thread.
class PacketDriver {
public:
  virtual ~PacketDriver() = default;

  /// Snapshot the local input before the first transfer.
  virtual void begin(const TensorPlan& tensor, Rank rank) = 0;
  /// Supply the exact wire bytes. The pointer remains valid until the
  /// next callback. Events are global transfer indices in plan order.
  virtual Input send(std::size_t event) = 0;
  /// Consume this packet before returning. The driver must validate
  /// incoming arithmetic packets, including copies of reduced results.
  virtual void receive(std::size_t event, Input packet) = 0;
  /// Stage the result and return the local number of saturated outputs.
  /// Keep the result private until Communicator::drive returns success.
  virtual std::size_t finish() = 0;
};

struct Receipt {
  std::size_t saturated;
  Statistics global;
  Report report;
};

} // namespace aigpu::ccl::transport

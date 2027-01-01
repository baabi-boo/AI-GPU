// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "guard.h"
#include "hbm/controller.h"

namespace vortex::b2::hbm {

/// Edge model for a shared guard directly connected to one native
/// controller. Both pieces of state have the same clock domain.
class Guarded {
public:
  Guarded(const Ownership& ownership, const Timing& timing)
      : guard_(ownership)
      , controller_(ownership.layout(), timing) {}

  void reset();

  /// Returns the client index accepted, if any. No transport latency
  /// is inserted between the two sets of registers.
  std::optional<uint32_t> advance(const std::vector<Client>& clients,
                                  const std::vector<Feedback>& channels);

  const Guard& guard() const {
    return guard_;
  }

  const Controller& controller() const {
    return controller_;
  }

private:
  Guard guard_;
  Controller controller_;
};

} // namespace vortex::b2::hbm

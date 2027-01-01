// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "device.h"
#include "patrol.h"

namespace vortex::b2::hbm {

/// A patrol occupies one dedicated guard client. All controls and the
/// foreground activity indicator are explicit, registered input streams.
class Walker : public SimObject<Walker> {
public:
  Walker(const SimContext& context, const std::string& name,
         const Ownership& ownership, uint32_t depth);

  /// Elaboration only. Other clients remain available to foreground
  /// applications. The selected guard client must be unbound.
  static Ptr attach(const std::string& name, GuardedDevice& device, uint32_t client, uint32_t depth);

  SimChannel<Sweep> sweeps;
  SimChannel<Control> controls;
  SimChannel<bool> foreground;
  SimChannel<Summary> summaries;
  SimChannel<Access> requests;
  SimChannel<Result> responses;

  const Patrol& view() const {
    return patrol_;
  }

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<Walker>;

private:
  Patrol patrol_;
  bool busy_ = false;
};

} // namespace vortex::b2::hbm

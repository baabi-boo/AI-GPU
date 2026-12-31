// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "array.h"
#include "hbm/experiment.h"

namespace vortex::b2::hbm {

class GuardedDevice : public SimObject<GuardedDevice>, public Physical {
public:
  GuardedDevice(const SimContext& context, const std::string& name, const Layout& layout,
                const Timing& timing, uint32_t depth, const GuardConfig& config);

  Ports<Access> requests;
  Ports<Result> responses;

  const Guarded& view() const {
    return model_;
  }

  bool pending_data() const {
    return model_.guard().stats().live || model_.controller().stats().live;
  }

  Client input(uint32_t client) const;

protected:
  void on_reset();
  void on_tick();
  friend class vortex::SimObject<GuardedDevice>;

private:
  GuardedDevice(const SimContext& context, const std::string& name,
                const Ownership& ownership, const Timing& timing, uint32_t depth);

  Guarded model_;
  std::vector<Client> inputs_;
  std::vector<std::optional<Result>> outputs_;
};

using GuardedStack = TimedStack<GuardedDevice, GuardConfig>;

/// A pre-edge snapshot for comparing both sides of the beat guard.
struct GuardSample {
  std::vector<Client> clients;
  std::optional<uint32_t> admission;
  std::vector<std::optional<Result>> results;
  bool fault = false;
  Sample native;

  void capture(const GuardedDevice& device);
};

} // namespace vortex::b2::hbm

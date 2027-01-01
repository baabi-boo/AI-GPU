// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "timed.h"

namespace vortex::b2 {

/// Own a standalone simulation process. Construct the session before
/// its topology and release it only after the final sample.
class SimulationSession {
public:
  SimulationSession() {
    if (!SimPlatform::instance().initialize()) {
      throw std::runtime_error("cannot initialize the timed simulation");
    }
  }

  ~SimulationSession() {
    SimPlatform::instance().finalize();
  }

  SimulationSession(const SimulationSession&) = delete;
  SimulationSession& operator=(const SimulationSession&) = delete;
};

} // namespace vortex::b2

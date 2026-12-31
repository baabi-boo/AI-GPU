// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "coordinator.h"
#include "drain.h"
#include "guard/array.h"

namespace vortex::b2::axi {

struct Input {
  Management control;
  PortsArray<Offer> ports;
};

struct Output {
  Control control;
  PortsArray<DrainOutput> ports;
  bool guard_fault;
};

/// Two guarded AXI requesters share the same beat address space.
/// Each instance has exactly one controller clock, including all
/// drain, window, arbitration and command scheduler registers.
class Pair {
public:
  explicit Pair(const hbm::Layout& layout = hbm::Layout{}, const hbm::Timing& timing = {});

  void reset();
  bool busy() const;
  Output signals(bool accept) const;
  void advance(const Input& input, const std::vector<hbm::Feedback>& channels);

  const Coordinator& coordinator() const {
    return coordinator_;
  }

  const Drain& port(size_t index) const {
    return ports_.at(index);
  }

  const hbm::Guarded& memory() const {
    return memory_;
  }

private:
  PortsArray<Peer> peers() const;

  Coordinator coordinator_{};
  PortsArray<Drain> ports_{};
  hbm::Guarded memory_;
  std::vector<hbm::Client> clients_;
};

} // namespace vortex::b2::axi

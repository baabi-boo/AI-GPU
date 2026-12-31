// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/axi.h"

namespace vortex::b2::axi {

struct Management {
  std::optional<SetWindow> proposal;
  bool accept = false;
};

/// The selected receipt's fields can affect combinational ready
/// even when valid is low. Bound drains drive zero fields then.
struct Peer {
  bool ready = false;
  bool valid = false;
  Receipt response{};
};

struct Control {
  bool ready = false;
  std::optional<Acknowledgement> response;
  PortsArray<std::optional<Proposal>> proposals;
  PortsArray<bool> accept{};
  PortsArray<Grant> grants{};
  bool fault = false;
};

/// One shared command slot with an exact mirror of two exclusive
/// configuration sinks. Foreign replies never modify that mirror.
class Coordinator {
public:
  void reset();
  std::optional<Proposal> proposal(size_t port) const;
  Control signals(bool accept, const PortsArray<Peer>& peers) const;
  void advance(const Management& command, const PortsArray<Peer>& peers);

  bool ready() const {
    return phase_ == Phase::idle;
  }

  bool fault() const {
    return fault_;
  }

  const Grant& grant(size_t port) const {
    return grants_.at(port);
  }

private:
  enum class Phase {
    idle,
    send,
    wait,
    conflict
  };

  bool matches(const Receipt& receipt) const;
  bool eligible(const Receipt& receipt) const;

  Phase phase_ = Phase::idle;
  PortsArray<Grant> grants_{};
  SetWindow selected_{};
  bool blocked_ = false;
  bool fault_ = false;
};

} // namespace vortex::b2::axi

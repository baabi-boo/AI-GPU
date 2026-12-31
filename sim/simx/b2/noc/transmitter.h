// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bridge.h"
#include "b2/noc/protection.h"

#include <memory>
#include "ringqueue.h"

namespace vortex::b2::noc {

struct Injection {
  Messages host;
  uint8_t credits = 0;
  Policy policy;
  Placement placement;
  uint8_t fault = 0;
};

struct Transmission {
  Ready ready;
  Link outgoing;
  uint8_t exhausted = 0;
  uint32_t injected = 0;
  uint32_t stalls = 0;
};

struct InjectionStats {
  std::array<uint64_t, virtual_networks> sent{};
  uint64_t locks = 0;
  uint64_t boosted = 0;
  uint64_t corruptions = 0;
  uint64_t excess_credits = 0;
  uint64_t overlapping_responses = 0;
};

/// Four depth-four ingress FIFOs feed one registered output link.
/// Flow control is in credits per virtual channel, independent of
/// host-side queue capacity.
class Transmitter {
public:
  Transmitter(const Geometry& geometry, uint32_t node);

  void reset();
  Transmission signals(const Injection& input) const;
  Transmission advance(const Injection& input);
  bool busy() const;

  bool owes_response_tail() const {
    return bridge_.response_tail();
  }

  uint32_t queued(size_t network) const {
    return queues_.at(network).size();
  }

  uint8_t credits(size_t channel) const {
    return credits_.at(channel);
  }

  const InjectionStats& stats() const {
    return stats_;
  }

private:
  struct Grant {
    std::optional<size_t> network;
    bool boosted = false;
    bool stalled = false;
  };

  Available available() const;
  Grant choose(const Policy& policy) const;
  Transmission output(const Ready& ready) const;
  void account(const Grant& grant, uint8_t returned);
  void launch(size_t network, uint8_t fault);
  void check(const Injection& input) const;

  Packetizer bridge_;
  uint32_t depth_;
  uint32_t mask_ = 1;
  std::array<RingQueue<Flit>, virtual_networks> queues_;
  std::array<uint8_t, virtual_channels> credits_{};
  std::array<uint8_t, virtual_networks> age_{};
  std::optional<size_t> lock_;
  bool priority_data_ = false;
  Link link_;
  uint32_t injected_ = 0;
  uint32_t stalls_ = 0;
  InjectionStats stats_{};
};

} // namespace vortex::b2::noc

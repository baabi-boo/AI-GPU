// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bridge.h"
#include "b2/noc/protection.h"

#include <memory>
#include "ringqueue.h"

namespace vortex::b2::noc {

struct Ejection {
  Link incoming;
  Ready ready;
};

struct Reception {
  Messages host;
  uint8_t credits = 0;
  bool corrected = false;
  bool uncorrectable = false;
  bool alert = false;
  bool overflow = false;
  uint32_t correctable_count = 0;
  uint32_t uncorrectable_count = 0;
  uint32_t ejected = 0;
};

struct EjectionStats {
  std::array<uint64_t, virtual_channels> returned{};
  std::array<uint64_t, virtual_channels> dropped{};
  std::array<uint64_t, virtual_networks> escape_service{};
  uint64_t contended = 0;
};

/// Five physical queues feeding four assembly inputs. Native and
/// escape traffic may contend for any of the assembly inputs.
class Receiver {
public:
  explicit Receiver(const Geometry& geometry);

  void reset();
  Reception signals(const Ejection& input) const;
  Reception advance(const Ejection& input);
  bool busy() const;

  uint32_t queued(size_t channel) const {
    return queues_.at(channel).size();
  }

  bool malformed() const {
    return bridge_.fault();
  }

  const EjectionStats& stats() const {
    return stats_;
  }

private:
  struct Selection {
    Links links;
    std::optional<size_t> target;
    bool escape = false;
    bool contention = false;
  };

  Selection select() const;
  Reception output(const Selection& selection, const Decapsulation& result,
                   const std::optional<Decoded>& decoded) const;
  void consume(const Selection& selection, uint8_t credits);
  void account(const Decoded& decoded, bool full);

  Assembly bridge_;
  std::array<RingQueue<Flit>, virtual_channels> queues_;
  std::array<bool, virtual_networks> native_lock_{};
  std::array<bool, virtual_networks> prefer_escape_{};
  std::optional<size_t> escape_lock_;
  bool overflow_ = false;
  bool alert_ = false;
  uint32_t correctable_ = 0;
  uint32_t uncorrectable_ = 0;
  uint32_t ejected_ = 0;
  EjectionStats stats_{};
};

} // namespace vortex::b2::noc

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "intake.h"

namespace vortex::b2::noc {

using QualityCounts = std::array<uint32_t, 4>;
using Deficits = std::array<uint8_t, 4>;

enum class Service {
  normal,
  reload,
  critical,
  escape
};

struct Candidate {
  Quality quality;
  uint16_t age;
  bool escape;
};

struct Selection {
  size_t index = 0;
  unsigned tier = 0;
  Service service = Service::normal;
  bool promoted = false;
};

using Contention = Channels<std::optional<Candidate>>;
using Winner = std::optional<Selection>;

struct ArbitrationCounts {
  QualityCounts grants{};
  Deficits remaining{};
  uint32_t reloads = 0;
};

/// A five-input deficit arbiter shared by the switch input and
/// output passes. Only grants acknowledged by the second pass
/// consume a turn or change a first-pass deficit.
class Arbiter {
public:
  explicit Arbiter(const Policy& policy = {});

  void reset(const Policy& policy);
  Winner choose(const Contention& requests, const Policy& policy) const;
  Winner advance(const Contention& requests, const Policy& policy, bool acknowledged);

  const ArbitrationCounts& counters() const {
    return counters_;
  }

private:
  friend class SwitchAllocator;

  void acknowledge(const Selection& winner, const Policy& policy);
  void reload(const Policy& policy);

  std::array<size_t, 4> first_{};
  size_t escape_first_ = 0;
  ArbitrationCounts counters_;
};

struct Lane {
  size_t port = 0;
  size_t vc = 0;

  constexpr size_t index() const {
    return port * virtual_channels + vc;
  }

  static constexpr Lane at(size_t index) {
    return {index / virtual_channels, index % virtual_channels};
  }
};

struct Crosspoint {
  Lane source;
  Network network = Network::request;
  std::optional<uint16_t> child;
};

using Crossings = Compass<std::optional<Crosspoint>>;
using Stalls = Compass<bool>;

struct SwitchCounts {
  uint32_t grants = 0;
  uint32_t conflicts = 0;
  uint32_t promoted = 0;
  uint32_t reloads = 0;
  Compass<uint32_t> per_port{};
  QualityCounts per_class{};
};

struct Switching {
  Compass<Winner> nominations;
  Compass<Winner> awards;
  Grid<bool> granted{};
  Crossings crossings;
};

/// Select at most one unicast from each input and for each output.
/// The second arbitration sees the same requests' original priority
/// fields, independently of occupancy in the first pass.
class SwitchAllocator {
public:
  explicit SwitchAllocator(const Policy& policy = {});

  void reset(const Policy& policy);
  Switching advance(const Grid<Demand>& requests, const CreditState& credits,
                    const Policy& policy, const Stalls& stalled = {});

  SwitchCounts counters() const;
  const ArbitrationCounts& incoming(Direction port) const;
  const ArbitrationCounts& outgoing(Direction port) const;

private:
  Compass<Arbiter> inputs_;
  Compass<Arbiter> outputs_;
  Compass<uint32_t> grants_{};
  uint32_t conflicts_ = 0;
  uint32_t promoted_ = 0;
};

} // namespace vortex::b2::noc

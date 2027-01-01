// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arbitration.h"

namespace vortex::b2::noc {

struct CrossbarCounts {
  Compass<bool> rejected{};
  Compass<uint32_t> per_output{};
  Channels<uint32_t> per_channel{};

  bool fault() const;
  uint32_t total() const;
};

/// Selectors are encoded as coordinates instead of two one-hot buses.
/// A collision or an impossible coordinate masks that output for the
/// edge and records the offending output in the sticky diagnostics.
class Crossbar {
public:
  explicit Crossbar(const Geometry& geometry);

  void reset();
  Compass<Link> advance(const Grid<Link>& heads,
                        const Crossings& switched, const Crossings& replicated);

  const CrossbarCounts& counters() const {
    return counters_;
  }

private:
  uint32_t width_;
  CrossbarCounts counters_;
};

struct LinkCounts {
  Compass<uint32_t> launched{};
  Compass<uint32_t> stalled{};
  uint32_t correctable = 0;
  uint32_t uncorrectable = 0;
};

struct Departure {
  Compass<Link> flits;
  Compass<Integrity> integrity{};

  bool fault() const;
  bool busy() const;
  Grid<bool> firing() const;
};

/// Output registers retain both the flit and its diagnostic pulses
/// across an explicit hold. The standalone router never asserts hold.
class Latch {
public:
  void reset();
  void advance(const Compass<Link>& incoming, const Stalls& holds = {});

  const Departure& output() const {
    return current_;
  }

  const LinkCounts& counters() const {
    return counters_;
  }

private:
  Departure current_;
  LinkCounts counters_;
};

} // namespace vortex::b2::noc

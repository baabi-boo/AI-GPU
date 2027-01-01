// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "engine.h"
#include "reorder.h"
#include "monitor/advisor.h"
#include "monitor/age.h"
#include "monitor/capture.h"
#include "monitor/shaper.h"

namespace vortex::b2::noc {

struct RateStep {
  Quality quality = Quality::low;
  uint8_t committed = 0;
  uint8_t peak = 0;
};

struct ExtensionInput {
  bool die = false;
  Policy policy;
  Link observed;
  Coordinate current;
  Coordinate destination;
  Direction input = Direction::local;
  Grid<uint8_t> credits{};
  ActivityMap activity{};

  bool deadlock = false;
  bool error = false;
  bool adaptive = true;
  bool shaping = true;
  bool reorder = false;
  bool marking = true;
  bool capture = true;
  bool freeze = false;
  bool collective_ready = true;
  bool reorder_ready = true;
  bool acknowledge = true;

  uint16_t flush = 0;
  CaptureAccess trace;
  std::optional<RateStep> rate;
  std::optional<TreeCommand> configure;
};

struct ExtensionDecision {
  Admission order;
  AgeAward award;
  bool collective = false;
};

/// The fabric tap fans out to a reorder engine and an always-ready
/// collective engine. The aggregate ready signal covers the reorder
/// path only. No copy delivered here is fed back into a data link.
class Extension {
public:
  explicit Extension(const Geometry& geometry, const Policy& policy = {});

  void reset(const Policy& policy = {});
  ExtensionDecision signals(const ExtensionInput& input) const;
  ExtensionDecision advance(const ExtensionInput& input);
  Performance performance() const;
  uint8_t throttle(uint32_t node) const;

  const Collectives& collectives() const {
    return collectives_;
  }

  const Reorder& reorder() const {
    return reorder_;
  }

  const Capture& trace() const {
    return trace_;
  }

  const Advisor& advisor() const {
    return advisor_;
  }

  const Shaper& shaper() const {
    return shaper_;
  }

  const AgeMatrix& ages() const {
    return ages_;
  }

  const Congestion& congestion() const {
    return congestion_;
  }

private:
  struct Sample {
    ExtensionDecision decision;
    AgeRequests requests;
    AgePolicy priority;
    OrderControl order;
    TreeInput tree;
    Consultation query;
    Shaping shaping;
    Nodes<Attempt> attempts{};
    ActivityMap activity{};
  };

  Sample prepare(const ExtensionInput& input) const;
  void capture(const ExtensionInput& input);

  Geometry geometry_;
  Collectives collectives_;
  Reorder reorder_;
  Capture trace_;
  Advisor advisor_;
  Shaper shaper_;
  AgeMatrix ages_;
  Congestion congestion_;
};

} // namespace vortex::b2::noc

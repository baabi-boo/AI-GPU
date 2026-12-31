// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "bridge.h"
#include "window.h"

namespace vortex::b2::axi {

struct DrainInput {
  Offer host;
  std::optional<Proposal> proposal;
  bool accept_receipt = false;
  bool guard_ready = false;
  std::optional<Result> result;
};

struct DrainOutput {
  Return host;
  bool ready;
  std::optional<Receipt> receipt;
  std::optional<Access> request;
  std::optional<Delivery> delivery;
  Faults faults;
  bool open;
  bool writing;
  bool reading;
};

/// Grant replacement fences only accepted AXI addresses. A held
/// receipt on either return channel still owns the old grant.
class Drain {
public:
  void reset();
  DrainOutput signals(bool proposing) const;
  void advance(const DrainInput& input);
  bool busy() const;
  std::optional<Receipt> receipt() const;

  const Window& window() const {
    return window_;
  }

  const Bridge& bridge() const {
    return bridge_;
  }

  bool ready() const {
    return phase_ == Phase::idle;
  }

private:
  enum class Phase {
    idle,
    drain,
    wait
  };

  bool owns(const Receipt& receipt) const;
  void track(const Offer& input, const Return& output);

  Bridge bridge_{Writes::guarded};
  Window window_{};
  Phase phase_ = Phase::idle;
  bool installed_ = false;
  Proposal candidate_{};
  std::optional<uint8_t> write_;
  std::optional<uint8_t> read_;
  uint32_t remaining_ = 0;
  bool fault_ = false;
};

} // namespace vortex::b2::axi

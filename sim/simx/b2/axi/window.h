// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/axi.h"

namespace vortex::b2::axi {

struct WindowInput {
  std::optional<Proposal> proposal;
  bool accept_receipt = false;
  std::optional<Access> access;
  bool accept_delivery = false;
  bool guard_ready = false;
  std::optional<Result> result;
};

/// Single-owner filter at the whole-beat boundary. Local denials
/// return through the same held response slot as guard completions.
class Window {
public:
  void reset();
  void advance(const WindowInput& input);

  bool idle() const {
    return phase_ == Phase::idle;
  }

  bool fault() const {
    return fault_;
  }

  const Grant& grant() const {
    return grant_;
  }

  std::optional<Receipt> receipt() const;
  std::optional<Access> request() const;
  std::optional<Delivery> delivery() const;

private:
  enum class Phase {
    idle,
    configure,
    offer,
    wait,
    deliver
  };

  void start(const Access& request, bool foreign);
  void complete(const Result& result);

  Phase phase_ = Phase::idle;
  Grant grant_{};
  Proposal candidate_{};
  Access owner_{};
  uint8_t next_ = 0;
  uint8_t owed_ = 0;
  bool suspect_ = false;
  bool fault_ = false;
  Delivery delivery_{};
};

} // namespace vortex::b2::axi

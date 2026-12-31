// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/lanes.h"

namespace vortex::b2::tmem {

/// One output register and one tile of storage. A tile uses the first
/// accepted row's tag and layout, even if subsequent controls differ.
class Formatter {
public:
  enum class Phase {
    Start,
    Collect,
    Drain,
  };

  Phase phase() const {
    return phase_;
  }

  size_t position() const {
    return position_;
  }

  bool valid() const {
    return valid_;
  }

  const Output& output() const {
    return output_;
  }

  uint32_t operations() const {
    return operations_;
  }

  bool busy() const {
    return phase_ != Phase::Start || valid_;
  }

  bool ready(bool consumer_ready) const;

  /// Consume an optional beat and retire the previous output at one edge.
  /// Returns whether the offered beat was accepted.
  bool advance(const Input* input, bool consumer_ready);
  void reset();

private:
  void deposit(const Vector& row);
  void produce();

  Phase phase_ = Phase::Start;
  Tile tile_{};
  Layout layout_;
  uint8_t tag_ = 0;
  size_t position_ = 0;
  Output output_;
  bool valid_ = false;
  uint32_t operations_ = 0;
};

} // namespace vortex::b2::tmem

// SPDX-License-Identifier: Apache-2.0
#include "formatter.h"

namespace vortex::b2::tmem {

void Formatter::reset() {
  *this = Formatter{};
}

bool Formatter::ready(bool consumer_ready) const {
  return phase_ == Phase::Collect ||
         (phase_ == Phase::Start && (!valid_ || consumer_ready));
}

void Formatter::deposit(const Vector& row) {
  for (size_t lane = 0; lane < kLanes; ++lane) {
    tile_[position_][lane] = uint32_t(row[lane]);
  }
  ++position_;
  if (position_ == kLanes) {
    position_ = 0;
    phase_ = Phase::Drain;
  }
}

void Formatter::produce() {
  output_ = column(tile_, position_, layout_, tag_);
  valid_ = true;
  ++position_;
  if (position_ == kLanes) {
    ++operations_;
    phase_ = Phase::Start;
    position_ = 0;
  }
}

bool Formatter::advance(const Input* input, bool consumer_ready) {
  bool accepted = input && ready(consumer_ready);
  if (accepted) {
    input->layout.validate();
  }
  if (consumer_ready) {
    valid_ = false;
  }
  if (phase_ == Phase::Drain) {
    if (!valid_) {
      produce();
    }
    return false;
  }
  if (!accepted) {
    return false;
  }
  if (phase_ == Phase::Collect) {
    deposit(input->lanes);
  } else if (input->layout.tiled()) {
    phase_ = Phase::Collect;
    tag_ = input->tag;
    layout_ = input->layout;
    deposit(input->lanes);
  } else {
    output_ = transform(*input);
    valid_ = true;
    ++operations_;
  }
  return true;
}

} // namespace vortex::b2::tmem

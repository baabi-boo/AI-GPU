// SPDX-License-Identifier: Apache-2.0
#include "counters.h"

#include <limits>

namespace vortex::b2::noc {

namespace {

using Field = uint32_t Performance::*;

constexpr std::array<Field, 10> fields{
  &Performance::watchdog,
  &Performance::uncorrectable,
  &Performance::correctable,
  &Performance::branches,
  &Performance::switch_conflicts,
  &Performance::allocation_conflicts,
  &Performance::stalls,
  &Performance::routed,
  &Performance::ejected,
  &Performance::injected
};

} // namespace

PerformanceBits Performance::pack() const {
  PerformanceBits::Words words;
  for (size_t i = 0; i < fields.size(); ++i) {
    words[i] = this->*fields[i];
  }
  return PerformanceBits(words);
}

Performance Performance::unpack(const PerformanceBits& bits) {
  Performance result;
  for (size_t i = 0; i < fields.size(); ++i) {
    result.*fields[i] = bits.words()[i];
  }
  return result;
}

Performance Performance::delta(const Performance& earlier) const {
  Performance result;
  for (auto member : fields) {
    result.*member = this->*member - earlier.*member;
  }
  return result;
}

Performance& Performance::operator+=(const Performance& increment) {
  for (auto member : fields) {
    this->*member += increment.*member;
  }
  return *this;
}

Accumulator::Accumulator(const Performance& origin)
    : previous_(origin) {}

void Accumulator::observe(const Performance& counters) {
  auto difference = counters.delta(previous_);
  constexpr auto maximum = std::numeric_limits<uint64_t>::max();
  if (samples_ == maximum) {
    throw std::overflow_error("too many router counter samples");
  }
  auto next = values_;
  for (size_t i = 0; i < fields.size(); ++i) {
    uint64_t amount = difference.*fields[i];
    if (amount > maximum - next[i]) {
      throw std::overflow_error("router counter accumulation overflow");
    }
    next[i] += amount;
  }
  ++samples_;
  values_ = next;
  previous_ = counters;
}

uint64_t Accumulator::value(uint32_t Performance::*field) const {
  for (size_t i = 0; i < fields.size(); ++i) {
    if (field == fields[i]) {
      return values_[i];
    }
  }
  throw std::invalid_argument("unknown NoC performance field");
}

} // namespace vortex::b2::noc

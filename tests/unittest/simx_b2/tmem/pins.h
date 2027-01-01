// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "check.h"
#include "noc/fields.h"

#include <algorithm>

namespace pins {

using vortex::b2::noc::Fields;

template <size_t Width, class Wire>
void drive(Wire& pin, const Fields<Width>& values) {
  for (size_t word = 0; word < values.words().size(); ++word) {
    pin[word] = values.words()[word];
  }
}

template <size_t Width, class Wire>
Fields<Width> read(const Wire& pin) {
  typename Fields<Width>::Words source;
  for (size_t word = 0; word < source.size(); ++word) {
    source[word] = pin[word];
  }
  return Fields<Width>(source);
}

inline uint64_t bits(check::Random& random) {
  uint64_t high = random.next();
  return (high << 32) | random.next();
}

} // namespace pins

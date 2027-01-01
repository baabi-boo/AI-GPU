// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "pins.h"
#include "tmem/transfer.h"

namespace pins {

template <size_t Bits, class Wire, class Value, size_t Count>
void send(Wire& wire, const std::array<Value, Count>& values) {
  Fields<Bits * Count> fields;
  for (size_t i = 0; i < Count; ++i) {
    fields.put(Bits * i, Bits, values[i]);
  }
  if constexpr (Bits * Count <= 64) {
    wire = fields.get(0, Bits * Count);
  } else {
    drive(wire, fields);
  }
}

template <size_t Bits, class Wire, class Value, size_t Count>
void compare(const Wire& wire, const std::array<Value, Count>& expected) {
  Fields<Bits * Count> fields;
  if constexpr (Bits * Count <= 64) {
    fields.put(0, Bits * Count, wire);
  } else {
    fields = read<Bits * Count>(wire);
  }
  for (size_t i = 0; i < Count; ++i) {
    REQUIRE(fields.get(Bits * i, Bits) == expected[i]);
  }
}

struct Coordinates {
  static constexpr size_t count = vortex::b2::tmem::kLanes;
  std::array<uint16_t, count> banks{};
  std::array<uint16_t, count> words{};
  uint8_t upper = 0;

  explicit Coordinates(const vortex::b2::tmem::Locations& target) {
    for (size_t lane = 0; lane < count; ++lane) {
      banks[lane] = target[lane].bank;
      words[lane] = target[lane].word;
      upper |= unsigned(target[lane].upper) << lane;
    }
  }
};

inline vortex::b2::tmem::Transfer transfer(check::Random& rng, unsigned index) {
  using namespace vortex::b2::tmem;
  Transfer input;
  input.valid = index % 13 == 0 ? 255 : rng.next();
  for (size_t lane = 0; lane < kLanes; ++lane) {
    auto& dest = input.target[lane];
    dest.bank = rng.next() % (index % 3 ? 3 : kBanks);
    dest.word = rng.next() % (index % 5 ? 2 : kDepth);
    dest.upper = bool(rng.next() & 1);
    input.data[lane] = bits(rng);
    input.enable[lane] = index % 2 ? 1u << lane : rng.next();
    if (index % 13 == 0) {
      dest.bank = 31;
      dest.word = 1023;
    }
    if (index % 11 == 0) {
      input.enable[lane] = lane % 3 == 1 ? 0 : 0xff;
    }
  }
  return input;
}

inline vortex::b2::tmem::Returns returns(check::Random& rng) {
  vortex::b2::tmem::Returns response;
  response.valid = rng.next();
  response.corrected = rng.next();
  response.failed = rng.next();
  for (auto& data : response.data) {
    data = bits(rng);
  }
  return response;
}

} // namespace pins

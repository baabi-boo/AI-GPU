// SPDX-License-Identifier: Apache-2.0
#include "secded.h"

namespace vortex::b2::hbm {

namespace {

bool bit(const uint8_t* bytes, unsigned index) {
  return (bytes[index / 8] >> (index % 8)) & 1;
}

void toggle(uint8_t* bytes, unsigned index) {
  bytes[index / 8] ^= uint8_t(1u << (index % 8));
}

bool check_bit(unsigned position) {
  return (position & (position - 1)) == 0;
}

} // namespace

Codeword encode(const Beat& data) {
  Codeword result{};
  for (size_t lane = 0; lane < 8; ++lane) {
    auto source = data.data() + lane * 8;
    auto target = result.data() + lane * 9;
    unsigned index = 0;
    unsigned syndrome = 0;
    bool parity = false;
    for (unsigned position = 1; position <= 71; ++position) {
      if (!check_bit(position) && bit(source, index++)) {
        toggle(target, position - 1);
        syndrome ^= position;
        parity = !parity;
      }
    }
    for (unsigned place = 1; place <= 64; place <<= 1) {
      if (syndrome & place) {
        toggle(target, place - 1);
        parity = !parity;
      }
    }
    if (parity) {
      toggle(target, 71);
    }
  }
  return result;
}

Decoded decode(const Codeword& code) {
  Decoded result;
  result.repaired = code;
  for (unsigned lane = 0; lane < 8; ++lane) {
    auto word = result.repaired.data() + lane * 9;
    unsigned syndrome = 0;
    bool odd = bit(word, 71);
    for (unsigned position = 1; position <= 71; ++position) {
      if (bit(word, position - 1)) {
        odd = !odd;
        syndrome ^= position;
      }
    }
    if (odd && syndrome <= 71) {
      toggle(word, syndrome ? syndrome - 1 : 71);
      result.corrected_lanes |= uint8_t(1u << lane);
    } else if (syndrome) {
      result.failed_lanes |= uint8_t(1u << lane);
      continue;
    }
    unsigned index = 0;
    for (unsigned position = 1; position <= 71; ++position) {
      if (!check_bit(position)) {
        if (bit(word, position - 1)) {
          toggle(result.data.data() + lane * 8, index);
        }
        ++index;
      }
    }
  }
  if (result.failed_lanes) {
    result.data.fill(0);
  }
  return result;
}

} // namespace vortex::b2::hbm

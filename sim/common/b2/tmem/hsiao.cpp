// SPDX-License-Identifier: Apache-2.0
#include "hsiao.h"

#include <stdexcept>

namespace vortex::b2::tmem {

namespace {

using Columns = std::array<uint8_t, kCodeBits>;

/// Enumerate signatures in lexicographic order of their set bit positions.
/// All 56 weight-three columns are used, then eight weight-five columns.
constexpr Columns signatures() {
  Columns columns{};
  size_t next = 0;
  for (unsigned weight : {3u, 5u}) {
    std::array<unsigned, 5> places{};
    for (unsigned i = 0; i < weight; ++i) {
      places[i] = i;
    }
    while (next < kDataBits) {
      uint8_t signature = 0;
      for (unsigned i = 0; i < weight; ++i) {
        signature |= 1u << places[i];
      }
      columns[next++] = signature;
      unsigned end = weight;
      while (end && places[end - 1] == kCheckBits - weight + end - 1) {
        --end;
      }
      if (!end) {
        break;
      }
      ++places[end - 1];
      for (unsigned i = end; i < weight; ++i) {
        places[i] = places[i - 1] + 1;
      }
    }
  }
  for (unsigned i = 0; i < kCheckBits; ++i) {
    columns[kDataBits + i] = 1u << i;
  }
  return columns;
}

constexpr auto kColumnsByBit = signatures();

constexpr bool consistent() {
  std::array<bool, 256> seen{};
  for (auto value : kColumnsByBit) {
    if (seen[value]) {
      return false;
    }
    seen[value] = true;
    bool odd = false;
    while (value) {
      value &= value - 1;
      odd = !odd;
    }
    if (!odd) {
      return false;
    }
  }
  return true;
}

static_assert(consistent(), "check columns must be distinct and odd weight");

/// A zero entry means there is no correction for this syndrome.
constexpr auto correction_positions() {
  std::array<uint8_t, 256> positions{};
  for (size_t i = 0; i < kColumnsByBit.size(); ++i) {
    positions[kColumnsByBit[i]] = i + 1;
  }
  return positions;
}

/// Fold each byte into a check byte before reduction across the word.
constexpr auto byte_contributions() {
  std::array<std::array<uint8_t, 256>, kDataBits / 8> table{};
  for (size_t byte = 0; byte < table.size(); ++byte) {
    for (unsigned value = 1; value < 256; ++value) {
      uint8_t result = 0;
      for (unsigned bit = 0; bit < 8; ++bit) {
        if (value & (1u << bit)) {
          result ^= kColumnsByBit[byte * 8 + bit];
        }
      }
      table[byte][value] = result;
    }
  }
  return table;
}

constexpr auto kCorrection = correction_positions();
constexpr auto kByteParity = byte_contributions();

} // namespace

Word Word::bit(size_t index) {
  if (index >= kCodeBits) {
    throw std::out_of_range("bit outside tensor memory codeword");
  }
  if (index >= kDataBits) {
    return {0, uint8_t(1u << (index - kDataBits))};
  }
  return {uint64_t(1) << index, 0};
}

uint8_t parity(uint64_t data) {
  uint8_t result = 0;
  for (const auto& slice : kByteParity) {
    result ^= slice[uint8_t(data)];
    data >>= 8;
  }
  return result;
}

uint8_t syndrome(Word word) {
  return word.parity ^ parity(word.data);
}

Encoded encode(uint64_t data, Injection injection, bool valid) {
  Word word{data, parity(data)};
  if (injection.enabled) {
    word = word ^ injection.mask;
  }
  return {word, valid, valid && injection.active()};
}

Decoded decode(Word word, bool valid) {
  Decoded result{word, valid, syndrome(word)};
  if (!valid || result.syndrome == 0) {
    return result;
  }
  auto position = kCorrection[result.syndrome];
  if (!position) {
    result.status = Integrity::Uncorrectable;
    return result;
  }
  result.index = position - 1;
  result.status = Integrity::Corrected;
  result.word = word ^ Word::bit(result.index);
  return result;
}

void IntegrityReport::sample(const Decoded& decoded) {
  if (!decoded.valid) {
    return;
  }
  if (decoded.corrected()) {
    ++bits.at(decoded.index);
    if (decoded.parity_only()) {
      ++fixed_parity;
    } else {
      ++fixed_data;
    }
  } else if (decoded.uncorrectable()) {
    ++failed;
  }
  ++examined;
}

} // namespace vortex::b2::tmem

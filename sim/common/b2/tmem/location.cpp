// SPDX-License-Identifier: Apache-2.0
#include "location.h"

#include <algorithm>
#include <stdexcept>

namespace vortex::b2::tmem {

namespace {
void validate(Cell cell) {
  if (cell.row >= kRows || cell.column >= kColumns) {
    throw std::out_of_range("tensor memory cell out of bounds");
  }
}

void validate(Location location) {
  if (location.bank >= kBanks || location.word >= kDepth) {
    throw std::out_of_range("tensor memory word out of bounds");
  }
}

uint16_t mask(uint16_t row, Swizzle mode) {
  switch (mode) {
  case Swizzle::Linear:
    return 0;
  case Swizzle::Bytes32:
    return row & 7;
  case Swizzle::Bytes64:
    return row & 15;
  case Swizzle::Bytes128:
    return row & 31;
  }
  throw std::invalid_argument("unknown tensor memory swizzle");
}
} // namespace

Location locate(Cell cell, Swizzle mode) {
  validate(cell);
  auto bank = (cell.column & 31) ^ mask(cell.row, mode);
  auto word = (cell.row << 3) | (cell.column >> 6);
  return {uint16_t(bank), uint16_t(word), bool(cell.column & 32)};
}

Cell unpack_address(Location location, Swizzle mode) {
  validate(location);
  uint16_t row = location.word >> 3;
  auto column = ((location.word & 7) << 6) | (location.upper ? 32 : 0)
              | (location.bank ^ mask(row, mode));
  return {row, uint16_t(column)};
}

Cell cell_at(uint32_t byte_offset) {
  if (byte_offset >= kCapacity || byte_offset % kCellBytes) {
    throw std::invalid_argument("unaligned or out-of-range tensor memory offset");
  }
  auto index = byte_offset / kCellBytes;
  return {uint16_t(index / kColumns), uint16_t(index % kColumns)};
}

uint32_t cell_offset(Cell cell) {
  validate(cell);
  return (cell.row * kColumns + cell.column) * kCellBytes;
}

uint32_t bank_offset(Location location) {
  validate(location);
  auto base = (location.bank * kDepth + location.word) * kWordBytes;
  return base + (location.upper ? kCellBytes : 0);
}

uint64_t align_cell(uint32_t data, bool upper) {
  return uint64_t(data) << (upper ? 32 : 0);
}

uint32_t extract_cell(uint64_t data, bool upper) {
  return uint32_t(data >> (upper ? 32 : 0));
}

uint8_t align_enable(uint8_t enable, bool upper) {
  if (enable > 15) {
    throw std::invalid_argument("cell byte enables exceed four bits");
  }
  return enable << (upper ? 4 : 0);
}

uint64_t merge_bytes(uint64_t current, uint64_t update, uint8_t enable) {
  uint64_t mask = 0;
  for (size_t i = 0; i < kWordBytes; ++i) {
    if (enable & (1u << i)) {
      mask |= uint64_t(255) << (8 * i);
    }
  }
  return (current & ~mask) | (update & mask);
}

Footprint measure(const Locations& locations, uint8_t valid) {
  Footprint result;
  for (size_t i = 0; i < kLanes; ++i) {
    if (!(valid & (1u << i))) {
      continue;
    }
    const auto location = locations[i];
    validate(location);
    ++result.active;
    result.banks |= 1u << location.bank;
    auto demand = ++result.demand[location.bank];
    result.peak = std::max(result.peak, demand);
    for (size_t j = 0; j < i; ++j) {
      if (!(valid & (1u << j)) || locations[j].bank != location.bank) {
        continue;
      }
      uint8_t pair = (1u << i) | (1u << j);
      result.shared_bank |= pair;
      if (locations[j].same_word(location)) {
        result.shared_word |= pair;
      }
      if (locations[j] == location) {
        result.shared_cell |= pair;
      }
    }
  }
  return result;
}

Placement compare(const Cells& cells, uint8_t valid) {
  Placement result;
  uint8_t best = kLanes + 1;
  for (size_t i = 0; i < result.alternatives.size(); ++i) {
    auto mode = static_cast<Swizzle>(i);
    Locations positions;
    for (size_t lane = 0; lane < kLanes; ++lane) {
      if (valid & (1u << lane)) {
        positions[lane] = locate(cells[lane], mode);
      }
    }
    auto& choice = result.alternatives[i];
    choice = measure(positions, valid);
    if (choice.peak < best) {
      best = choice.peak;
      result.recommendation = mode;
    }
  }
  return result;
}

} // namespace vortex::b2::tmem

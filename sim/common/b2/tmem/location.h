// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace vortex::b2::tmem {

constexpr size_t kRows = 128;
constexpr size_t kColumns = 512;
constexpr size_t kBanks = 32;
constexpr size_t kDepth = 1024;
constexpr size_t kLanes = 8;
constexpr size_t kCellBytes = 4;
constexpr size_t kWordBytes = 8;
constexpr size_t kCapacity = kCellBytes * kRows * kColumns;
static_assert(kCapacity == kBanks * kDepth * kWordBytes);

enum class Swizzle : uint8_t {
  Linear = 0,
  Bytes32,
  Bytes64,
  Bytes128,
};

struct Cell {
  uint16_t row = 0;
  uint16_t column = 0;

  bool operator==(Cell other) const {
    return row == other.row && column == other.column;
  }
};

struct Location {
  uint16_t bank = 0;
  uint16_t word = 0;
  bool upper = false;

  bool same_word(Location other) const {
    return bank == other.bank && word == other.word;
  }

  bool operator==(Location other) const {
    return same_word(other) && upper == other.upper;
  }
};

using Cells = std::array<Cell, kLanes>;
using Locations = std::array<Location, kLanes>;

/// Map a logical 32-bit cell to a bank, a word and one half of that word.
Location locate(Cell cell, Swizzle mode);

/// Invert a physical location using the same swizzle as the producer.
Cell unpack_address(Location location, Swizzle mode);

/// Convert a row-major logical byte offset into an aligned cell.
Cell cell_at(uint32_t byte_offset);

/// Linear addresses for a dense host image and a bank-major image.
uint32_t cell_offset(Cell cell);
uint32_t bank_offset(Location location);

/// Restrict a 32-bit update to one half of a bank word.
uint64_t align_cell(uint32_t data, bool upper);
uint32_t extract_cell(uint64_t data, bool upper);
uint8_t align_enable(uint8_t enable, bool upper);

/// Merge enabled bytes from a bank write with the current word.
uint64_t merge_bytes(uint64_t current, uint64_t update, uint8_t enable);

/// Summarize the active lanes of a single address issue.
struct Footprint {
  uint32_t banks = 0;
  uint8_t active = 0;
  uint8_t shared_bank = 0;
  uint8_t shared_word = 0;
  uint8_t shared_cell = 0;
  std::array<uint8_t, kBanks> demand{};
  uint8_t peak = 0;
};

Footprint measure(const Locations& locations, uint8_t valid);

struct Placement {
  Swizzle recommendation = Swizzle::Linear;
  std::array<Footprint, 4> alternatives{};
};

/// Minimize peak requests per bank, preferring smaller swizzles on a tie.
Placement compare(const Cells& cells, uint8_t valid);

} // namespace vortex::b2::tmem

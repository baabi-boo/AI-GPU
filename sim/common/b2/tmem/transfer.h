// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "lanes.h"

namespace vortex::b2::tmem {

using CellData = std::array<uint32_t, kLanes>;
using ByteMasks = std::array<uint8_t, kLanes>;

/// A transfer uses physical word addresses. The half selector travels
/// with the lane for clients that use the 32-bit cell interface.
struct Transfer {
  uint8_t valid = 0;
  Locations target{};
  Vector data{};
  ByteMasks enable{};

  void validate() const;

  bool active(size_t lane) const {
    return lane < kLanes && ((valid >> lane) & 1u);
  }

  Footprint footprint() const {
    return measure(target, valid);
  }
};

struct Returns {
  uint8_t valid = 0;
  Vector data{};
  uint8_t corrected = 0;
  uint8_t failed = 0;
};

/// Build a masked read, ignoring coordinates of inactive lanes.
Transfer read_cells(const Cells& cells, Swizzle mode, uint8_t valid);

/// Lift each lane's four byte enables and payload into its selected half.
Transfer write_cells(const Cells& cells, Swizzle mode, uint8_t valid,
                     const CellData& data, const ByteMasks& enable);

/// Extract the requested halves. Unavailable or failed lanes yield zero.
/// Retain the response masks to distinguish a real zero from missing data.
CellData collect_cells(const Transfer& request, const Returns& response);

/// Compact representation of one operation per physical bank.
using BankWords = std::array<uint16_t, kBanks>;
using BankData = std::array<uint64_t, kBanks>;
using BankMasks = std::array<uint8_t, kBanks>;

struct BankTargets {
  uint32_t valid = 0;
  BankWords addresses{};

  bool active(size_t bank) const {
    return bank < kBanks && ((valid >> bank) & 1u);
  }

  bool matches(Location position) const {
    return active(position.bank) && addresses[position.bank] == position.word;
  }

  void validate() const;
};

struct BankUpdates {
  BankTargets targets;
  BankData data{};
  BankMasks enable{};
};

struct BankReplies {
  uint32_t valid = 0;
  BankData data{};
  uint32_t corrected = 0;
  uint32_t failed = 0;
};

struct MergePorts {
  BankTargets active;
  uint32_t committing = 0;
  BankData data{};

  bool commits(Location position) const {
    return position.bank < kBanks && ((committing >> position.bank) & 1u) &&
           active.addresses[position.bank] == position.word;
  }
};

} // namespace vortex::b2::tmem

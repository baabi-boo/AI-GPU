// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "hbm.h"

#include <vector>

namespace vortex::b2::hbm {

enum class Kind : uint8_t {
  read,
  write,
  scrub,
  invalid
};

/// Address and strobe are physical. A set bit writes one byte.
struct Access {
  Kind kind = Kind::read;
  uint64_t address = 0;
  uint32_t tag = 0;
  Beat data{};
  uint64_t strobe = UINT64_MAX;
};

struct Result {
  Kind kind = Kind::read;
  uint32_t tag = 0;
  Beat data{};
  bool corrected = false;
  bool error = false;
};

struct Client {
  std::optional<Access> access;
  bool ready = false;
};

struct GuardConfig {
  uint32_t clients = 3;
  uint32_t depth = 8;
  uint32_t client_bits = 8;
};

/// The native tag encodes generation, phase and slot, from most to
/// least significant. Different phases of a masked write never alias.
struct Identity {
  uint32_t generation;
  bool write;
  uint32_t slot;
};

class Ownership {
public:
  Ownership(const Layout& layout, const GuardConfig& config);

  const Layout& layout() const {
    return layout_;
  }

  const GuardConfig& config() const {
    return config_;
  }

  uint32_t next(uint32_t epoch) const {
    return (epoch + 1) & epochs_;
  }

  uint32_t encode(Identity id) const;

  /// Return a decoded wire value, even if the slot does not exist.
  Identity decode(uint32_t tag) const;
  void validate(const Access& access) const;
  void validate(const std::vector<Client>& clients) const;

private:
  Layout layout_;
  GuardConfig config_;
  uint32_t slot_bits_;
  uint32_t epochs_;
  uint32_t tag_limit_;
};

/// Apply a strobe in increasing byte significance.
Beat merge(const Beat& original, const Beat& replacement, uint64_t strobe);

} // namespace vortex::b2::hbm

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "access.h"

namespace vortex::b2::hbm {

using Bytes = std::vector<uint8_t>;

/// Part of a byte interval inside a single memory beat.
struct Fragment {
  uint64_t beat;
  uint64_t offset;
  uint32_t first;
  uint32_t length;
};

/// An interval may end at the final byte in a 64-bit address space.
/// Never form an exclusive end address in the caller's address domain.
class Span {
public:
  Span(const Layout& layout, uint64_t address, uint64_t bytes);

  uint64_t bytes() const {
    return bytes_;
  }

  uint64_t count() const {
    return count_;
  }

  Fragment locate(uint64_t index) const;

  /// Return an aligned write beat. An optional binary enable vector
  /// restricts the update to individual bytes in the interval.
  Access write(uint64_t index, uint32_t tag, const Bytes& data, const Bytes& enable = {}) const;

  /// Copy only the requested lanes, preserving all other fragments.
  void unpack(uint64_t index, const Beat& source, Bytes& destination) const;

private:
  uint64_t address_;
  uint64_t bytes_;
  uint64_t count_;
};

} // namespace vortex::b2::hbm

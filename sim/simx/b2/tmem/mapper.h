// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "tmem/location.h"

namespace vortex::b2::tmem {

/// Forward mapping always uses the logical coordinates. A diagnostic
/// request may independently specify physical addresses to invert.
struct AddressBatch {
  uint8_t valid = 0;
  Swizzle mode = Swizzle::Linear;
  Cells cells{};
  bool invert = false;
  Locations physical{};
};

struct Mapped {
  uint8_t valid = 0;
  Locations physical{};
  Cells inverse{};
  uint8_t bijective = 0;

  Footprint footprint() const {
    return measure(physical, valid);
  }
};

class Mapper {
public:
  /// Evaluate all data paths. Validity only gates the request counter.
  static Mapped evaluate(const AddressBatch& input);

  /// A registered sample is available independently of the bypass selection.
  const Mapped& registered() const {
    return previous_;
  }

  uint32_t operations() const {
    return operations_;
  }

  void reset();
  void advance(const AddressBatch& input);

private:
  Mapped previous_;
  uint32_t operations_ = 0;
};

} // namespace vortex::b2::tmem

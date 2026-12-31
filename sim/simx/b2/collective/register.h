// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/monitor/sample.h"

namespace vortex::b2::noc {

/// On acceptance only the outer valid bit drops. The underlying
/// link, including its embedded valid bit, retains the last transfer.
struct OutputRegister {
  Link held;
  bool valid = false;

  bool writable(bool ready) const {
    return !valid || ready;
  }

  Link visible() const {
    return valid ? held : Link{};
  }

  void write(const Flit& flit) {
    held = flit;
    valid = true;
  }
};

/// Physical source tags use a five-bit linear index even when the
/// geometry has fewer nodes. This conversion intentionally wraps.
inline uint32_t source_tag(const Geometry& geometry, Coordinate source) {
  return (source.y * geometry.x() + source.x) & 31;
}

} // namespace vortex::b2::noc

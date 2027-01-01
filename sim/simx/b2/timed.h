// SPDX-License-Identifier: Apache-2.0
#pragma once

#ifdef SIMX_FUNCTIONAL
#error "A bounded timing simulation requires the timed SimObject kernel"
#endif

#include "simobject.h"

#include <stdexcept>

namespace vortex::b2 {

inline uint32_t channel_capacity(uint32_t capacity) {
  if (!capacity || capacity > 4096) {
    throw std::invalid_argument("invalid B2 transport capacity");
  }
  return capacity;
}

/// Host drivers and elaboration helpers cannot share a port already
/// owned by an elaborated module.
inline void require_unbound(const SimChannelBase& channel) {
  if (channel.sink() || channel.source()) {
    throw std::logic_error("B2 transport endpoint already bound");
  }
}

/// An indexed collection of fixed-depth endpoints. Credits return
/// after the pop cycle, independent of consumer elaboration order.
template <typename Packet>
class Ports {
public:
  Ports(SimObjectBase* owner, uint32_t count, uint32_t capacity)
      : channels_(count, SimChannel<Packet>(owner, channel_capacity(capacity))) {
    for (auto& channel : channels_) {
      channel.set_registered_ready(true);
    }
  }

  Ports(const Ports&) = delete;
  Ports& operator=(const Ports&) = delete;

  SimChannel<Packet>& operator[](size_t index) {
    return channels_.at(index);
  }

  const SimChannel<Packet>& operator[](size_t index) const {
    return channels_.at(index);
  }

  size_t size() const {
    return channels_.size();
  }

private:
  std::vector<SimChannel<Packet>> channels_;
};

} // namespace vortex::b2

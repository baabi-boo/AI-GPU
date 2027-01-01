// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/noc/payload.h"

namespace vortex::b2::noc {

using Links = std::array<Link, virtual_networks>;
using Available = std::array<bool, virtual_networks>;

struct Encapsulation {
  Links links;
  Ready acceptance;
};

/// Serialize coherent operations into the four packet streams.
/// Both data-bearing paths can owe a tail at the same time.
class Packetizer {
public:
  Packetizer(const Geometry& geometry, uint32_t node)
      : formatter_(geometry, node) {}

  void reset();
  Encapsulation signals(const Messages& offered, const Available& space, Placement placement) const;
  Encapsulation advance(const Messages& offered, const Available& space, Placement placement);

  bool request_tail() const {
    return request_.has_value();
  }

  bool response_tail() const {
    return response_.has_value();
  }

  uint32_t active_cycles() const {
    return cycles_;
  }

private:
  Formatter formatter_;
  std::optional<Request> request_;
  std::optional<Response> response_;
  uint32_t cycles_ = 0;
};

struct Decapsulation {
  Available accepted{};
  Messages messages;
};

/// One packet under assembly for the request stream and one for
/// data responses. Complete data competes with single-flit replies.
class Assembly {
public:
  void reset();
  Decapsulation signals(const Links& links, Ready ready) const;
  Decapsulation advance(const Links& links, Ready ready);

  bool partial() const {
    return request_ || response_;
  }

  bool fault() const {
    return fault_;
  }

  uint32_t active_cycles() const {
    return cycles_;
  }

private:
  std::optional<Request> request_;
  std::optional<Response> response_;
  bool prefer_data_ = true;
  bool fault_ = false;
  uint32_t cycles_ = 0;
};

} // namespace vortex::b2::noc

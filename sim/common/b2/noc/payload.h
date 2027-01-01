// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "coherence.h"

namespace vortex::b2::noc {

struct Placement {
  bool die = false;
  bool dual_die = false;
};

/// Stateless packet formatter at an NIU. Coherence records retain
/// the full five-bit node numbers. Route coordinates use the low
/// mesh-local residue, including for a non-power-of-two geometry.
class Formatter {
public:
  Formatter(const Geometry& geometry, uint32_t node);

  Flit first(const Request& request, Placement placement) const;
  Flit first(const Snoop& snoop, Placement placement) const;
  Flit first(const Response& response, Placement placement) const;
  Flit last(const Request& request, Placement placement) const;
  Flit last(const Response& response, Placement placement) const;

private:
  Coordinate point(uint8_t node) const;
  Header header(const Request& request, Placement placement) const;
  Header header(const Response& response, Placement placement) const;

  Geometry geometry_;
  Coordinate local_;
};

Request request_from(const Flit& head);
Snoop snoop_from(const Flit& head);
Response response_from(const Flit& head);

} // namespace vortex::b2::noc

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "wires.h"
#include "noc/traffic.h"

namespace wires {

inline Workload workload(uint32_t count, uint64_t seed) {
  Workload traffic;
  check::Random rng(seed);
  for (size_t side = 0; side < 2; ++side) {
    auto& source = traffic.transmit[side];
    for (uint32_t i = 0; i < count; ++i) {
      auto req = request(rng);
      req.address = uint64_t{i} << 6;
      req.id = i;
      source.requests.push_back({i, req});
      auto probe = snoop(rng);
      probe.id = i;
      source.snoops.push_back({i, probe});
      auto rsp = response(rng);
      rsp.id = i;
      rsp.address = uint64_t{i} << 6;
      rsp.op = (i & 1) ? Reply::ack : Reply::exclusive;
      source.responses.push_back({i, rsp});
    }
    traffic.backpressure[side] = {
      {0, 180, {true, true, true}},
      {200, 700, {false, true, false}},
      {720, 975, {true, false, false}},
      {990, 1610, {false, false, true}}
    };
  }
  return traffic;
}

} // namespace wires

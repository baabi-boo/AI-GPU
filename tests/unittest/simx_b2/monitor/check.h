// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "router/check.h"
#include "b2/monitor/sample.h"

namespace monitor_check {

using namespace vortex::b2::noc;
using router_check::field;
using router_check::mask;
using wires::coin;

inline const Geometry geometry(2, 2, 8);
constexpr size_t sites = 4;

inline void vary(Grid<bool>& grid, check::Random& random, unsigned rate) {
  for (auto& port : grid) {
    for (auto& occupied : port) {
      occupied = random.next() % 16 < rate;
    }
  }
}

inline Fields<lane_count * sites> positions(const ActivityMap& activity) {
  Fields<lane_count * sites> bits;
  for (size_t i = 0; i < sites; ++i) {
    bits.put(i * lane_count, lane_count, router_check::flags(activity[i].busy));
  }
  return bits;
}

inline Policy policy(check::Random& random) {
  Policy result;
  result.starvation = coin(random) ? random.next() % 128 : 0;
  result.boost = coin(random) ? random.next() % 32 : 0;
  result.strict = coin(random);
  for (auto& weight : result.weight) {
    weight = random.next() % 16;
  }
  return result;
}

void decisions();
void pressure();
void capture();

} // namespace monitor_check

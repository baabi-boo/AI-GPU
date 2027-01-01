// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "b2/router/counters.h"

#include <utility>

namespace vortex::b2::noc {

constexpr size_t max_nodes = 16;
constexpr size_t max_links = 48;
constexpr size_t lane_count = directions * virtual_channels;

template <typename T>
using Nodes = std::array<T, max_nodes>;

template <typename T>
using Classes = std::array<T, 4>;

/// Horizontal directed pairs in row order precede the vertical
/// pairs in row order. Within a pair east or south comes first.
size_t link_count(const Geometry& geometry);
size_t link_number(const Geometry& geometry, uint32_t node, Direction output);
std::pair<uint32_t, Direction> link_source(const Geometry& geometry, size_t index);

uint32_t flatten(const Grid<bool>& occupancy);
Channels<bool> by_network(const Grid<bool>& occupancy);

/// Pre-edge wires observed at a single site. A direct congestion
/// experiment can intentionally drive its channel reduction separately.
struct SiteActivity {
  Grid<bool> busy{};
  Channels<bool> active{};
  bool starvation = false;
  bool progress = false;
  bool injected = false;
  bool ejected = false;
  Quality quality = Quality::normal;

  void sense(const Grid<bool>& occupied, const Compass<Link>& arrivals,
             const Link& local, bool alert);
};

using ActivityMap = Nodes<SiteActivity>;

struct SiteTotals {
  Performance router;
  uint32_t injected = 0;
  uint32_t ejected = 0;
  uint32_t stalls = 0;
  uint32_t correctable = 0;
  uint32_t uncorrectable = 0;
};

struct WireTotals {
  bool active = false;
  uint32_t transfers = 0;
  uint32_t errors = 0;
};

struct NetworkTotals {
  Nodes<SiteTotals> nodes{};
  std::array<WireTotals, max_links> links{};
  uint32_t trips = 0;
  uint16_t max_wait = 0;
};

} // namespace vortex::b2::noc

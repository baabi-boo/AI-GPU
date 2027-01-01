// SPDX-License-Identifier: Apache-2.0
#include "sample.h"

namespace vortex::b2::noc {

namespace {

size_t horizontal_count(const Geometry& geometry) {
  return 2 * (geometry.x() - 1) * geometry.y();
}

} // namespace

size_t link_count(const Geometry& geometry) {
  return horizontal_count(geometry) + 2 * geometry.x() * (geometry.y() - 1);
}

size_t link_number(const Geometry& geometry, uint32_t node, Direction output) {
  auto p = geometry.point(node);
  switch (output) {
  case Direction::north:
    if (p.y) {
      return horizontal_count(geometry) + 2 * (node - geometry.x()) + 1;
    }
    break;
  case Direction::east:
    if (uint32_t{p.x} + 1 < geometry.x()) {
      return 2 * (p.y * (geometry.x() - 1) + p.x);
    }
    break;
  case Direction::south:
    if (uint32_t{p.y} + 1 < geometry.y()) {
      return horizontal_count(geometry) + 2 * node;
    }
    break;
  case Direction::west:
    if (p.x) {
      return 2 * (p.y * (geometry.x() - 1) + p.x - 1) + 1;
    }
    break;
  default:
    break;
  }
  throw std::out_of_range("no directed link at this NoC output");
}

std::pair<uint32_t, Direction> link_source(const Geometry& geometry, size_t index) {
  if (index >= link_count(geometry)) {
    throw std::out_of_range("invalid NoC link index");
  }
  auto split = horizontal_count(geometry);
  bool reverse = index & 1;
  if (index < split) {
    uint32_t column_count = geometry.x() - 1;
    uint32_t pair = index / 2;
    uint32_t node = (pair / column_count) * geometry.x() + pair % column_count;
    return {node + reverse, reverse ? Direction::west : Direction::east};
  }
  uint32_t origin = (index - split) / 2;
  return {origin + (reverse ? geometry.x() : 0u), reverse ? Direction::north : Direction::south};
}

uint32_t flatten(const Grid<bool>& occupancy) {
  uint32_t result = 0;
  for (size_t p = 0; p < directions; ++p) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      if (occupancy[p][v]) {
        result |= 1u << (p * virtual_channels + v);
      }
    }
  }
  return result;
}

Channels<bool> by_network(const Grid<bool>& occupancy) {
  Channels<bool> result{};
  for (const auto& port : occupancy) {
    for (size_t v = 0; v < virtual_channels; ++v) {
      result[v] |= port[v];
    }
  }
  return result;
}

void SiteActivity::sense(const Grid<bool>& occupied, const Compass<Link>& arrivals,
                         const Link& local, bool alert) {
  busy = occupied;
  active = by_network(occupied);
  starvation = alert;
  ejected = local.has_value();
  progress = ejected;
  for (const auto& arrival : arrivals) {
    progress |= arrival.has_value();
  }
  auto& injection = arrivals[number(Direction::local)];
  injected = injection.has_value();
  quality = injected ? injection->header.quality : Quality::normal;
}

} // namespace vortex::b2::noc

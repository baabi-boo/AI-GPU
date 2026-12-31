// SPDX-License-Identifier: Apache-2.0
#include "crossbar.h"

namespace vortex::b2::noc {

bool CrossbarCounts::fault() const {
  for (bool error : rejected) {
    if (error) {
      return true;
    }
  }
  return false;
}

uint32_t CrossbarCounts::total() const {
  uint32_t sum = 0;
  for (auto count : per_output) {
    sum += count;
  }
  return sum;
}

Crossbar::Crossbar(const Geometry& geometry)
    : width_(geometry.x()) {}

void Crossbar::reset() {
  counters_ = {};
}

Compass<Link> Crossbar::advance(const Grid<Link>& heads,
                                const Crossings& switched, const Crossings& replicated) {
  Compass<Link> result;
  CrossbarCounts next = counters_;
  for (size_t p = 0; p < directions; ++p) {
    auto& selected = switched[p] ? switched[p] : replicated[p];
    if (!selected) {
      continue;
    }
    auto source = selected->source;
    if ((switched[p] && replicated[p]) || source.port >= directions || source.vc >= virtual_channels) {
      next.rejected[p] = true;
      continue;
    }
    auto network = selected->network;
    std::optional<uint16_t> child;
    if (replicated[p]) {
      child = selected->child.value_or(0);
    }
    // The selector drives valid independently of the selected data.
    // A legal grant always refers to a valid stored flit.
    auto flit = heads[source.port][source.vc].value_or(Flit{});
    flit.header = child_header(flit.header, network, child, width_);
    result[p] = flit;
    ++next.per_output[p];
    if (number(network) < virtual_channels) {
      ++next.per_channel[number(network)];
    }
  }
  counters_ = next;
  return result;
}

bool Departure::fault() const {
  for (const auto& check : integrity) {
    if (check.header || check.uncorrectable) {
      return true;
    }
  }
  return false;
}

bool Departure::busy() const {
  for (const auto& flit : flits) {
    if (flit) {
      return true;
    }
  }
  return false;
}

Grid<bool> Departure::firing() const {
  Grid<bool> used{};
  for (size_t p = 0; p < directions; ++p) {
    if (flits[p]) {
      auto v = number(flits[p]->header.network);
      if (v < virtual_channels) {
        used[p][v] = true;
      }
    }
  }
  return used;
}

void Latch::reset() {
  current_ = {};
  counters_ = {};
}

void Latch::advance(const Compass<Link>& incoming, const Stalls& holds) {
  Compass<Integrity> results{};
  for (size_t p = 0; p < directions; ++p) {
    if (incoming[p] && !holds[p]) {
      results[p] = inspect(*incoming[p]);
    }
  }
  for (size_t p = 0; p < directions; ++p) {
    if (holds[p]) {
      ++counters_.stalled[p];
      continue;
    }
    current_.flits[p] = incoming[p];
    current_.integrity[p] = results[p];
    if (incoming[p]) {
      ++counters_.launched[p];
      counters_.correctable += results[p].correctable;
      counters_.uncorrectable += results[p].uncorrectable;
      counters_.uncorrectable += results[p].header;
    }
  }
}

} // namespace vortex::b2::noc

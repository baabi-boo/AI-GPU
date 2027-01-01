// SPDX-License-Identifier: Apache-2.0
#include "forward.h"

#include <bitset>

namespace vortex::b2::tmem {

namespace {

unsigned count(uint8_t value) {
  return std::bitset<kLanes>(value).count();
}

} // namespace

void Forwarder::reset() {
  a_ = {};
  b_ = {};
  previous_ = {};
  activity_ = {};
}

void Forwarder::Overlay::append(uint64_t update, uint8_t mask) {
  data = merge_bytes(data, update, mask);
  enable |= mask;
}

Forwarder::Capture Forwarder::capture(const Transfer& read, const BankUpdates& writes,
                                     const MergePorts& merging) const {
  Capture record;
  record.valid = read.valid;
  record.target = read.target;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    if (!read.active(lane)) {
      continue;
    }
    auto position = read.target[lane];
    auto bank = position.bank;
    auto bit = 1u << lane;
    auto& overlay = record.combined[lane];

    // Previous bytes affect the data, but only a current full store
    // or a complete merged word invalidates the memory error flags.
    if (previous_.targets.matches(position)) {
      overlay.append(previous_.data[bank], previous_.enable[bank]);
    }
    if (merging.active.matches(position)) {
      overlay.append(merging.data[bank], 0xff);
      record.merge |= bit;
      record.replace |= bit;
    }
    if (writes.targets.matches(position)) {
      overlay.append(writes.data[bank], writes.enable[bank]);
      if (writes.enable[bank] == 0xff) {
        record.replace |= bit;
      }
    }
  }
  return record;
}

Forwarded Forwarder::forward(const Capture& record, const Returns& raw, const MergePorts& now) {
  Forwarded result;
  result.lanes = raw;
  result.replaced = record.replace;
  result.from_merge = record.merge;
  for (size_t lane = 0; lane < kLanes; ++lane) {
    auto bit = 1u << lane;
    if (!(record.valid & bit)) {
      continue;
    }
    auto position = record.target[lane];
    auto& data = result.lanes.data[lane];
    auto& overlay = record.combined[lane];
    if (now.commits(position)) {
      data = now.data[position.bank];
      result.replaced |= bit;
      result.from_merge |= bit;
    } else if (overlay.enable) {
      data = merge_bytes(data, overlay.data, overlay.enable);
    } else {
      continue;
    }
    result.hits |= raw.valid & bit;
  }
  result.lanes.corrected &= ~result.replaced;
  result.lanes.failed &= ~result.replaced;
  return result;
}

BothPorts Forwarder::observe(const Returns& a, const Returns& b, const MergePorts& now) const {
  now.active.validate();
  return {forward(a_, a, now), forward(b_, b, now)};
}

BothPorts Forwarder::advance(const ForwardRequest& input, const Returns& a, const Returns& b) {
  input.a.validate();
  input.b.validate();
  input.writes.targets.validate();
  auto result = observe(a, b, input.merging);
  a_ = capture(input.a, input.writes, input.merging);
  b_ = capture(input.b, input.writes, input.merging);
  previous_ = input.writes;
  activity_.hits += count(result.a.hits) + count(result.b.hits);
  activity_.reads_a += count(result.a.hits);
  activity_.reads_b += count(result.b.hits);
  for (const auto* port : {&result.a, &result.b}) {
    activity_.merge_hits += count(port->hits & port->from_merge);
    activity_.replaced += count(port->hits & port->replaced);
  }
  return result;
}

} // namespace vortex::b2::tmem

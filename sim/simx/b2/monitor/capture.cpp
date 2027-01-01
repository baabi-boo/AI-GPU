// SPDX-License-Identifier: Apache-2.0
#include "capture.h"

#include <algorithm>

namespace vortex::b2::noc {

namespace {

size_t capacity(size_t depth) {
  if (depth < 8 || depth > 65536 || (depth & (depth - 1))) {
    throw std::invalid_argument("invalid NoC capture depth");
  }
  return depth;
}

uint8_t source_id(Coordinate point, uint32_t width) {
  return (point.y * width + point.x) & 31;
}

void validate(const Observation& input, const CaptureFilter& filter) {
  if (input.flit) {
    input.flit->header.body();
  }
  if (input.congestion > Severity::critical || filter.networks >= (1u << virtual_channels)
      || (filter.node && *filter.node >= 32) || (filter.operation && *filter.operation >= 32)
      || (filter.minimum && *filter.minimum > Quality::critical)) {
    throw std::out_of_range("invalid capture observation or filter");
  }
}

} // namespace

Capture::Capture(const Geometry& geometry, size_t depth)
    : width_(geometry.x())
    , buffer_(capacity(depth)) {}

void Capture::reset() {
  std::fill(buffer_.begin(), buffer_.end(), Captured{});
  totals_ = {};
  state_ = {};
}

Captured Capture::at(size_t offset) const {
  if (buffer_.empty() || offset >= state_.count) {
    throw std::out_of_range("NoC capture offset exceeds retained history");
  }
  auto start = state_.wrapped ? state_.writer : 0;
  return buffer_[(start + offset) % depth()];
}

uint8_t Capture::Trigger::flags() const {
  return unsigned(match) | (unsigned(error) << 1) | (unsigned(deadlock) << 2)
       | (unsigned(severe || poison) << 3);
}

Capture::Trigger Capture::evaluate(const Observation& input, const CaptureFilter& filter) const {
  Trigger result{};
  result.error = filter.errors && input.error;
  result.deadlock = filter.deadlocks && input.deadlock;
  if (!input.flit) {
    return result;
  }
  auto& h = input.flit->header;
  result.poison = filter.poison && h.poison;
  result.severe = input.congestion >= Severity::severe;
  result.source = source_id(h.source, width_);
  bool node = !filter.node || *filter.node == result.source
           || *filter.node == source_id(h.destination, width_);
  bool mask = !filter.networks || ((filter.networks >> number(h.network)) & 1);
  bool priority = !filter.minimum || h.quality >= *filter.minimum;
  bool operation = !filter.operation || h.operation == *filter.operation;
  bool selected = filter.match_valid || filter.node || filter.networks;
  result.match = selected && node && mask && priority && operation;
  return result;
}

void Capture::record(const Observation& input, const Trigger& cause, const CapturePolicy& policy) {
  Captured entry;
  entry.valid = true;
  entry.timestamp = state_.cycle;
  entry.flags = cause.flags();
  if (input.flit) {
    entry.header = input.flit->header;
    for (size_t i = 0; i < 8; ++i) {
      entry.data |= uint64_t{input.flit->payload[i]} << (8 * i);
    }
  } else {
    entry.header.poison = cause.error;
    entry.header.network = cause.deadlock ? Network::escape : Network::request;
  }

  ++totals_.captures;
  totals_.errors += cause.error;
  totals_.deadlocks += cause.deadlock;
  if (cause.source < max_nodes) {
    totals_.sources |= 1u << cause.source;
  }
  auto v = number(entry.header.network);
  if (v < virtual_channels) {
    ++totals_.network[v];
  }
  ++totals_.quality[static_cast<size_t>(entry.header.quality)];
  auto digest = totals_.digest;
  totals_.digest = ((digest << 1) | (digest >> 31)) ^ uint32_t(entry.data) ^ entry.flags;

  buffer_[state_.writer] = entry;
  if (!state_.triggered) {
    state_.first = state_.writer;
  }
  state_.triggered = true;
  state_.holdoff = policy.holdoff;
  if (++state_.writer == depth()) {
    state_.writer = 0;
    state_.wrapped = true;
    state_.frozen |= policy.freeze_on_wrap;
  }
  if (state_.count < depth()) {
    ++state_.count;
  }
}

void Capture::read(const CaptureAccess& control) {
  if (control.read) {
    state_.read = buffer_[control.cursor ? state_.cursor : control.address];
  } else {
    state_.read.valid = false;
  }
  if (control.rewind) {
    state_.cursor = state_.wrapped ? state_.writer : 0;
  } else if (control.read && control.cursor) {
    state_.cursor = (state_.cursor + 1) % depth();
  }
}

void Capture::advance(const Observation& input, const CapturePolicy& policy,
                      const CaptureAccess& control) {
  validate(input, policy.filter);
  if (control.address >= depth() || policy.follow >= depth()) {
    throw std::out_of_range("NoC capture control exceeds address width");
  }
  if (control.clear) {
    auto cycle = state_.cycle;
    reset();
    state_.cycle = cycle;
    return;
  }
  auto cause = evaluate(input, policy.filter);
  bool follow = state_.armed;
  auto remaining = state_.remaining;
  bool enabled = policy.enabled && !state_.frozen && (!state_.holdoff || cause.fault());
  bool capture = enabled && (cause.active() || (follow && input.flit));
  if (policy.enabled && state_.frozen && cause.active()) {
    ++totals_.dropped;
  }

  // All read and trigger decisions use the old state, including
  // a simultaneous write to the selected cursor address.
  read(control);
  if (control.resume) {
    state_.frozen = false;
    state_.armed = false;
    state_.remaining = 0;
  }
  if (capture) {
    record(input, cause, policy);
    if (cause.fault() && policy.follow && !follow) {
      state_.armed = true;
      state_.remaining = policy.follow;
    } else if (follow) {
      if (remaining <= 1) {
        state_.frozen = true;
        state_.armed = false;
        state_.remaining = 0;
      } else {
        state_.remaining = remaining - 1;
      }
    }
  } else if (state_.holdoff) {
    --state_.holdoff;
  }
  ++state_.cycle;
}

} // namespace vortex::b2::noc

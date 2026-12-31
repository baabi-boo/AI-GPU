// SPDX-License-Identifier: Apache-2.0
#include "reorder.h"

#include <algorithm>

namespace vortex::b2::noc {

bool Stream::present(uint8_t sequence) const {
  if (sequence >= 16) {
    throw std::out_of_range("reorder sequence out of range");
  }
  return valid & (1u << sequence);
}

uint8_t Stream::acknowledgement() const {
  uint32_t doubled = valid | (uint32_t{valid} << 16);
  return (doubled >> (head & 15)) & 255;
}

bool Stream::gap() const {
  return valid && !present(head);
}

bool Stream::overdue(const OrderControl& policy) const {
  const auto limit = policy.timeout ? policy.timeout : 128;
  return gap() && age >= limit;
}

Reorder::Reorder(const Geometry& geometry)
    : geometry_(geometry) {}

void Reorder::reset() {
  streams_ = {};
  cursor_ = 0;
  status_ = {};
  totals_ = {};
}

const Stream& Reorder::stream(uint32_t node) const {
  if (node >= geometry_.size()) {
    throw std::out_of_range("unknown reorder stream");
  }
  return streams_[node];
}

Admission Reorder::inspect(const Link& input, bool ready, const OrderControl& policy) const {
  if ((policy.flush >> geometry_.size()) != 0) {
    throw std::invalid_argument("reorder flush outside geometry");
  }
  if (input) {
    input->header.body();
  }
  Admission result;
  if (!policy.enabled) {
    result.ready = status_.output.writable(ready);
    result.arrival = input ? Arrival::bypass : Arrival::none;
    return result;
  }
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    result.fault |= streams_[n].fault;
  }
  if (!input) {
    return result;
  }
  const auto& h = input->header;
  result.node = source_tag(geometry_, h.source);
  if (result.node >= geometry_.size()) {
    result.arrival = Arrival::invalid;
    return result;
  }
  const auto& stream = streams_[result.node];
  const auto ahead = (16 + h.sequence - stream.head) & 15;
  if (ahead >= 8) {
    result.arrival = Arrival::stale;
  } else if (stream.present(h.sequence)) {
    result.arrival = Arrival::duplicate;
  } else {
    result.arrival = ahead ? Arrival::ahead : Arrival::head;
    result.ready = !(policy.flush & (1u << result.node));
    result.skip_conflict = result.ready && !ahead && policy.skip && stream.overdue(policy);
  }
  return result;
}

void Reorder::sample() {
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    auto& stream = streams_[n];
    uint8_t count = 0;
    for (auto mask = stream.valid; mask; mask &= mask - 1) {
      ++count;
    }
    stream.occupancy = count;
    stream.peak = std::max(stream.peak, count);
  }
}

uint32_t Reorder::candidate() const {
  // The first drainable stream with eight entries outranks any
  // number of earlier low-occupancy streams.
  auto choice = geometry_.size();
  for (uint32_t i = 0; i < geometry_.size(); ++i) {
    auto n = (cursor_ + i) % geometry_.size();
    const auto& stream = streams_[n];
    if (stream.present(stream.head)) {
      if (stream.occupancy >= 8) {
        return n;
      }
      if (choice == geometry_.size()) {
        choice = n;
      }
    }
  }
  return choice;
}

void Reorder::release(uint32_t node) {
  auto& stream = streams_[node];
  const auto& flit = slots_[node][stream.head];
  status_.output.write(flit);
  ++totals_.retired;
  totals_.poison += flit.header.poison;
  totals_.bursts += stream.occupancy >= 8;
  cursor_ = (node + 1) % geometry_.size();
  stream.valid &= ~(1u << stream.head);
  stream.head = (stream.head + 1) & 15;
  stream.epochs += stream.head == 0;
  stream.age = 0;
}

void Reorder::wait(const OrderControl& policy, uint32_t selected) {
  bool skipped = false;
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    auto& stream = streams_[n];
    if (policy.flush & (1u << n)) {
      stream.valid = 0;
      stream.head = 0;
      stream.age = 0;
      stream.epochs = 0;
      stream.fault = false;
    } else if (n == selected) {
      release(n);
    } else if (stream.gap()) {
      const bool timeout = stream.overdue(policy);
      stream.max_age = std::max(stream.max_age, stream.age);
      stream.fault |= timeout;
      if (timeout && policy.skip) {
        stream.head = (stream.head + 1) & 15;
        stream.age = 0;
        skipped = true;
      } else if (stream.age != UINT16_MAX) {
        ++stream.age;
      }
    } else {
      stream.age = 0;
    }
  }
  totals_.skip_edges += skipped;
}

void Reorder::accept(const Admission& decision, const Link& input) {
  if (!decision.ready || !input) {
    return;
  }
  switch (decision.arrival) {
  case Arrival::bypass:
    status_.output.write(*input);
    ++totals_.retired;
    ++totals_.bypass;
    totals_.poison += input->header.poison;
    break;
  case Arrival::invalid:
  case Arrival::duplicate:
  case Arrival::stale:
    status_.duplicate = decision.arrival == Arrival::duplicate;
    status_.stale = decision.arrival == Arrival::stale;
    ++totals_.dropped;
    break;
  case Arrival::head:
  case Arrival::ahead: {
    auto sequence = input->header.sequence;
    slots_[decision.node][sequence] = *input;
    streams_[decision.node].valid |= 1u << sequence;
    totals_.buffered += decision.arrival == Arrival::ahead;
    break;
  }
  case Arrival::none:
    break;
  }
}

Admission Reorder::advance(Link input, bool ready, const OrderControl& policy) {
  auto decision = inspect(input, ready, policy);
  sample();
  status_.duplicate = false;
  status_.stale = false;
  if (ready) {
    status_.output.valid = false;
  }
  if (policy.enabled) {
    // A newly supplied head cannot cancel a timeout detected on
    // this edge. Expose that collision to the scheduler in inspect().
    auto drain = status_.output.valid ? geometry_.size() : candidate();
    wait(policy, drain);
  }
  accept(decision, input);
  return decision;
}

} // namespace vortex::b2::noc

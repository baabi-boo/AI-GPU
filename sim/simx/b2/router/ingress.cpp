// SPDX-License-Identifier: Apache-2.0
#include "ingress.h"
#include "b2/noc/protection.h"

namespace vortex::b2::noc {

Integrity inspect(const Flit& packet) {
  Integrity result;
  if (packet.header.poison) {
    return result;
  }
  result.header = packet.header.parity != parity(packet.header.body() << 3);
  if (packet.parity) {
    uint64_t folded = 0;
    for (size_t i = 0; i < packet.payload.size(); ++i) {
      folded ^= uint64_t{packet.payload[i]} << (8 * (i % 8));
    }
    unsigned syndrome = parity(folded) ^ packet.parity;
    if (syndrome) {
      syndrome ^= syndrome >> 4;
      syndrome ^= syndrome >> 2;
      syndrome ^= syndrome >> 1;
      result.correctable = syndrome & 1;
      result.uncorrectable = !result.correctable;
    }
  }
  return result;
}

Ingress::Ingress(const Geometry& geometry, Direction input)
    : local_(input == Direction::local) {
  auto depth = geometry.depth();
  if (number(input) >= directions || depth < 4 || (depth & (depth - 1))) {
    throw std::invalid_argument("invalid NoC router input or queue depth");
  }
  for (auto& queue : queues_) {
    queue = RingQueue<Flit>(depth);
  }
}

void Ingress::reset() {
  for (auto& queue : queues_) {
    queue.clear();
  }
  channels_ = {};
  credits_ = 0;
  stats_ = {};
}

bool Ingress::busy() const {
  if (credits_) {
    return true;
  }
  for (size_t i = 0; i < virtual_channels; ++i) {
    auto& channel = channels_[i];
    if (!queues_[i].empty() || channel.arriving.count || channel.departing.count) {
      return true;
    }
  }
  return false;
}

Fronts Ingress::heads() const {
  Fronts result{};
  for (size_t i = 0; i < virtual_channels; ++i) {
    if (!queues_[i].empty()) {
      result[i] = queues_[i].front();
    }
  }
  return result;
}

Snapshot Ingress::signals(const Link& offered) const {
  Snapshot result;
  result.heads = heads();
  result.credits = credits_;
  result.totals = stats_;
  for (size_t i = 0; i < virtual_channels; ++i) {
    auto& status = result.status[i];
    const auto& channel = channels_[i];
    status = channel.stats;
    status.occupancy = queues_[i].size();
    status.free = queues_[i].capacity() - status.occupancy;
    status.almost_full = status.free <= 2;
    status.almost_empty = status.occupancy <= 2;
    status.in_flight = channel.departing.count != 0;
    status.cut_through = queues_[i].empty() && offered && offered->header.starts()
                      && number(offered->header.network) == i;
  }
  return result;
}

void Ingress::Packet::track(const Header& header, bool receiving, bool local, QueueStatus& status) {
  if (!count) {
    status.framing |= !header.starts();
    status.framing |= receiving && local && header.multicast && !header.receivers;
    if (header.form == Form::head) {
      count = 1;
      id = header.id;
      next = (header.sequence + 1) & 15;
    }
    return;
  }
  status.framing |= header.starts();
  if (receiving) {
    status.sequence |= header.id != id || header.sequence != next;
    next = (header.sequence + 1) & 15;
  }
  if (count >= max_packet) {
    status.length = true;
  } else {
    ++count;
  }
  if (header.ends()) {
    count = 0;
  }
}

void Ingress::push(size_t c, const Flit& offered) {
  auto& channel = channels_[c];
  auto& status = channel.stats;
  auto& queue = queues_[c];
  if (queue.full()) {
    status.overflow = true;
    return;
  }

  Flit stored = offered;
  auto check = inspect(offered);
  // Zero parity is treated as an absent check at ingress.
  check.header &= offered.header.parity != 0;
  status.integrity.header |= check.header;
  status.integrity.correctable |= check.correctable;
  status.integrity.uncorrectable |= check.uncorrectable;
  stats_.correctable += check.correctable;
  stats_.uncorrectable += check.header || check.uncorrectable;
  stored.header.poison |= check.uncorrectable;
  channel.arriving.track(stored.header, true, local_, status);
  queue.push(stored);
  if (queue.size() > status.peak) {
    status.peak = queue.size();
  }
  ++status.enqueued;
  ++stats_.enqueued;
}

void Ingress::release(size_t c) {
  auto& channel = channels_[c];
  auto& status = channel.stats;
  auto& queue = queues_[c];
  if (queue.empty()) {
    status.underflow = true;
    return;
  }
  channel.departing.track(queue.front().header, false, local_, status);
  queue.pop();
  credits_ |= 1u << c;
  ++status.dequeued;
  ++stats_.dequeued;
}

void Ingress::advance(const Link& offered, uint8_t pop) {
  if (pop >> virtual_channels) {
    throw std::out_of_range("invalid NoC dequeue mask");
  }
  if (offered) {
    offered->header.body();
  }
  credits_ = 0;
  // The dual-port store can refill a full lane on the edge that
  // releases its old head. An empty lane cannot bypass to dequeue.
  for (size_t c = 0; c < virtual_channels; ++c) {
    if ((pop >> c) & 1) {
      release(c);
    }
  }
  if (offered) {
    auto c = number(offered->header.network);
    if (c >= virtual_channels) {
      channels_[0].stats.overflow = true;
    } else {
      push(c, *offered);
    }
  }
}

} // namespace vortex::b2::noc

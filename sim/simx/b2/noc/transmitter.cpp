// SPDX-License-Identifier: Apache-2.0
#include "transmitter.h"

namespace vortex::b2::noc {

namespace {

constexpr unsigned response = static_cast<unsigned>(Network::response);
constexpr unsigned data = static_cast<unsigned>(Network::data);

} // namespace

Transmitter::Transmitter(const Geometry& geometry, uint32_t node)
    : bridge_(geometry, node)
    , depth_(geometry.depth()) {
  for (auto& queue : queues_) {
    queue = RingQueue<Flit>(4);
  }
  while (mask_ < depth_) {
    mask_ = 2 * mask_ + 1;
  }
  reset();
}

void Transmitter::reset() {
  bridge_.reset();
  for (auto& queue : queues_) {
    queue.clear();
  }
  credits_.fill(depth_);
  age_.fill(0);
  lock_.reset();
  priority_data_ = false;
  link_.reset();
  injected_ = 0;
  stalls_ = 0;
  stats_ = {};
}

Available Transmitter::available() const {
  Available space{};
  for (size_t i = 0; i < queues_.size(); ++i) {
    space[i] = !queues_[i].full();
  }
  return space;
}

void Transmitter::check(const Injection& input) const {
  if (input.credits >> virtual_channels) {
    throw std::out_of_range("invalid NoC return credit mask");
  }
  input.policy.pack();
}

Transmission Transmitter::output(const Ready& ready) const {
  Transmission out{ready, link_, 0, injected_, stalls_};
  for (size_t i = 0; i < credits_.size(); ++i) {
    if (!credits_[i]) {
      out.exhausted |= 1u << i;
    }
  }
  return out;
}

Transmission Transmitter::signals(const Injection& input) const {
  check(input);
  return output(bridge_.signals(input.host, available(), input.placement).acceptance);
}

Transmitter::Grant Transmitter::choose(const Policy& policy) const {
  Grant selected;
  uint8_t waiting = 0;
  uint8_t urgent = 0;
  for (size_t i = 0; i < queues_.size(); ++i) {
    if (queues_[i].empty()) {
      continue;
    }
    if (!credits_[i]) {
      selected.stalled = true;
      continue;
    }
    waiting |= 1u << i;
    if (policy.boost && age_[i] >= policy.boost) {
      urgent |= 1u << i;
    }
  }
  if (lock_) {
    if ((waiting >> *lock_) & 1) {
      selected.network = lock_;
    }
    return selected;
  }
  selected.boosted = urgent != 0;
  if (urgent) {
    waiting = urgent;
  }
  if ((waiting & 12) == 12) {
    auto first = policy.weight[response];
    auto second = policy.weight[data];
    bool prefer_response = policy.strict || first >= second || !((first + second) & 15);
    bool prefer_data = urgent ? priority_data_ && !policy.strict
                              : priority_data_ || !prefer_response;
    selected.network = prefer_data ? data : response;
  } else if (waiting & 8) {
    selected.network = data;
  } else if (waiting & 4) {
    selected.network = response;
  } else if (waiting & 2) {
    selected.network = 1;
  } else if (waiting & 1) {
    selected.network = 0;
  }
  return selected;
}

void Transmitter::account(const Grant& grant, uint8_t returned) {
  for (size_t i = 0; i < credits_.size(); ++i) {
    bool consume = grant.network == i;
    bool refund = (returned >> i) & 1;
    if (consume != refund) {
      if (refund && credits_[i] >= depth_) {
        ++stats_.excess_credits;
      }
      // The hardware counter wraps at its field width on an
      // unsolicited credit. Preserve that result and diagnose it.
      credits_[i] = (credits_[i] + (refund ? 1u : mask_)) & mask_;
    }
  }
  for (size_t i = 0; i < queues_.size(); ++i) {
    if (queues_[i].empty() || grant.network == i) {
      age_[i] = 0;
    } else if (age_[i] != UINT8_MAX) {
      ++age_[i];
    }
  }
  stalls_ += grant.stalled;
  stats_.boosted += grant.boosted;
}

void Transmitter::launch(size_t network, uint8_t fault) {
  const auto& flit = queues_[network].front();
  if (flit.header.form == Form::head) {
    lock_ = network;
    ++stats_.locks;
  } else if (flit.header.ends()) {
    lock_.reset();
  }
  if (network == response || network == data) {
    priority_data_ = !priority_data_;
  }
  auto encoded = encode(flit, fault);
  link_ = encoded.flit;
  queues_[network].pop();
  stats_.corruptions += encoded.injected;
  ++stats_.sent[network];
  ++injected_;
}

Transmission Transmitter::advance(const Injection& input) {
  check(input);
  auto space = available();
  bool tail = bridge_.response_tail();
  auto formatted = bridge_.advance(input.host, space, input.placement);
  auto before = output(formatted.acceptance);
  auto grant = choose(input.policy);
  account(grant, input.credits);
  if (grant.network) {
    launch(*grant.network, input.fault);
  } else {
    link_.reset();
  }
  for (size_t i = 0; i < queues_.size(); ++i) {
    if (formatted.links[i] && space[i]) {
      queues_[i].push(*formatted.links[i]);
      if (i == response && tail) {
        ++stats_.overlapping_responses;
      }
    }
  }
  return before;
}

bool Transmitter::busy() const {
  if (link_ || lock_ || bridge_.request_tail() || bridge_.response_tail()) {
    return true;
  }
  for (const auto& queue : queues_) {
    if (!queue.empty()) {
      return true;
    }
  }
  return false;
}

} // namespace vortex::b2::noc

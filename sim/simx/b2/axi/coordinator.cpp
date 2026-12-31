// SPDX-License-Identifier: Apache-2.0
#include "coordinator.h"

#include <stdexcept>

namespace vortex::b2::axi {

void Coordinator::reset() {
  *this = Coordinator{};
}

bool Coordinator::matches(const Receipt& receipt) const {
  return receipt.tag == selected_.proposal.tag
      && receipt.status == selected_.proposal.grant.decision();
}

bool Coordinator::eligible(const Receipt& receipt) const {
  return phase_ == Phase::wait && !blocked_ && matches(receipt);
}

std::optional<Proposal> Coordinator::proposal(size_t port) const {
  if (phase_ == Phase::send && port == selected_.target) {
    return selected_.proposal;
  }
  return std::nullopt;
}

Control Coordinator::signals(bool accept, const PortsArray<Peer>& peers) const {
  Control out{};
  out.ready = ready();
  out.fault = fault_;
  out.grants = grants_;
  bool target = selected_.target;
  out.proposals[target] = proposal(target);
  const auto& peer = peers[target];
  if (phase_ == Phase::conflict) {
    out.response = Acknowledgement{target, {Decision::conflict, selected_.proposal.tag}};
  } else if (eligible(peer.response)) {
    out.accept[target] = accept;
    if (peer.valid) {
      out.response = Acknowledgement{target, peer.response};
    }
  }
  return out;
}

void Coordinator::advance(const Management& command, const PortsArray<Peer>& peers) {
  for (const auto& peer : peers) {
    if (peer.response.status > Decision::permissions) {
      throw std::out_of_range("unrepresentable configuration reply");
    }
  }
  bool target = selected_.target;
  const auto& peer = peers[target];
  bool qualified = eligible(peer.response);
  if (peers[!target].valid || (peer.valid && !qualified)) {
    fault_ = true;
  }
  if (peer.valid && (phase_ == Phase::send
      || (phase_ == Phase::wait && !matches(peer.response)))) {
    blocked_ = true;
  }

  switch (phase_) {
  case Phase::idle:
    if (command.proposal) {
      selected_ = *command.proposal;
      bool clash = selected_.proposal.grant.conflicts(grants_[!selected_.target]);
      blocked_ = !clash && peers[selected_.target].valid;
      phase_ = clash ? Phase::conflict : Phase::send;
    }
    break;
  case Phase::send:
    if (peer.ready) {
      phase_ = Phase::wait;
    }
    break;
  case Phase::wait:
    if (peer.valid && qualified && command.accept) {
      grants_[target] = peer.response.status == Decision::installed
                      ? selected_.proposal.grant : Grant{};
      phase_ = Phase::idle;
    }
    break;
  case Phase::conflict:
    if (command.accept) {
      phase_ = Phase::idle;
    }
    break;
  }
}

} // namespace vortex::b2::axi

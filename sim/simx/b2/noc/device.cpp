// SPDX-License-Identifier: Apache-2.0
#include "device.h"

namespace vortex::b2::noc {

namespace {

uint32_t slots(uint32_t delay) {
  if (!delay || delay > 4) {
    throw std::invalid_argument("registered NoC delay must be in 1..4");
  }
  return delay + 1;
}

template <typename Message>
std::optional<Message> front(const SimChannel<Message>& channel, bool enable) {
  if (enable && !channel.empty()) {
    return channel.peek();
  }
  return {};
}

template <typename Message>
void receive_one(SimChannel<Message>& channel, std::optional<Message>& target, bool take) {
  if (take && !channel.empty()) {
    target = channel.peek();
    channel.pop();
  }
}

template <typename Message>
bool offer(SimChannel<Message>& channel, const std::optional<Message>& packet) {
  return packet && channel.try_send(*packet);
}

} // namespace

void Setup::validate(const Geometry& geometry) const {
  geometry.point(node);
  if (geometry.depth() > 4 && geometry.depth() != 8) {
    throw std::invalid_argument("NoC credits exceed ejection capacity");
  }
  channel_capacity(capacity);
  policy.pack();
}

Interface::Interface(SimObjectBase* owner, uint32_t capacity)
    : requests(owner, channel_capacity(capacity))
    , snoops(owner, capacity)
    , responses(owner, capacity) {
  requests.set_registered_ready(true);
  snoops.set_registered_ready(true);
  responses.set_registered_ready(true);
}

Ready Interface::ready() const {
  return {!requests.full(), !snoops.full(), !responses.full()};
}

Messages Interface::peek(bool include_response) const {
  return {front(requests, true), front(snoops, true), front(responses, include_response)};
}

Messages Interface::receive(Ready take) {
  Messages result;
  receive_one(requests, result.request, take.request);
  receive_one(snoops, result.snoop, take.snoop);
  receive_one(responses, result.response, take.response);
  return result;
}

Ready Interface::send(const Messages& messages) {
  return {offer(requests, messages.request), offer(snoops, messages.snoop),
          offer(responses, messages.response)};
}

void Interface::check_free() const {
  require_unbound(requests);
  require_unbound(snoops);
  require_unbound(responses);
}

void Interface::bind(Interface& sink) {
  if (&sink == this) {
    throw std::invalid_argument("NoC endpoint cannot forward to itself");
  }
  check_free();
  sink.check_free();
  requests.bind(&sink.requests);
  snoops.bind(&sink.snoops);
  responses.bind(&sink.responses);
}

Cable::Cable(SimObjectBase* owner, uint32_t delay)
    : flits(owner, slots(delay))
    , returns(owner, slots(delay))
    , delay_(delay) {
  flits.set_registered_ready(true);
  returns.set_registered_ready(true);
}

void Cable::check_free() const {
  require_unbound(flits);
  require_unbound(returns);
}

void Cable::connect(Cable& downstream) {
  if (&downstream == this || delay_ != downstream.delay_) {
    throw std::invalid_argument("incompatible NoC link endpoints");
  }
  check_free();
  downstream.check_free();
  flits.bind(&downstream.flits);
  downstream.returns.bind(&returns);
}

Transit monitor(const Link& offered) {
  Transit result{offered};
  if (offered) {
    const auto& header = offered->header;
    auto syndrome = header.parity ^ parity(header.body() << 3);
    result.error = syndrome != 0;
    bool odd = false;
    while (syndrome) {
      odd = !odd;
      syndrome &= syndrome - 1;
    }
    result.multiple = result.error && !odd;
    result.forwarded->header.poison |= result.multiple;
  }
  return result;
}

Terminal::Terminal(const SimContext& context, const std::string& name, const Geometry& geometry,
                   const Setup& setup, uint32_t delay)
    : SimObject(context, name)
    , ingress(this, setup.capacity)
    , egress(this, setup.capacity)
    , inbound(this, delay)
    , outbound(this, delay)
    , setup_(setup)
    , depth_(geometry.depth())
    , tx_(geometry, setup.node)
    , rx_(geometry) {
  setup.validate(geometry);
}

void Terminal::on_reset() {
  tx_.reset();
  rx_.reset();
  link_ = {};
}

Injection Terminal::injection() const {
  // WORKAROUND: optionally withhold new replies while sending a data tail.
  // See b2_simx_niu.md, Single reply admission proposal.
  Injection input;
  input.host = ingress.peek(!setup_.serialize_replies || !tx_.owes_response_tail());
  if (!outbound.returns.empty()) {
    input.credits = outbound.returns.peek();
  }
  input.policy = setup_.policy;
  input.placement = setup_.placement;
  input.fault = setup_.injection;
  return input;
}

Ejection Terminal::ejection() const {
  return {front(inbound.flits, true), egress.ready()};
}

void Terminal::transfer(const Transmission& tx, const Reception& rx) {
  ingress.receive(tx.ready);
  egress.send(rx.host);
  if (!inbound.flits.empty()) {
    inbound.flits.pop();
  }
  if (!outbound.returns.empty()) {
    outbound.returns.pop();
  }

  auto transit = monitor(tx.outgoing);
  if (transit.forwarded) {
    if (!outbound.flits.try_send(*transit.forwarded, outbound.delay())) {
      throw std::logic_error("NoC receiver failed to consume the physical link");
    }
    ++link_.flits;
    link_.errors += transit.error;
    link_.sticky |= transit.error;
  }
  if (rx.credits && !inbound.returns.try_send(rx.credits, inbound.delay())) {
    throw std::logic_error("NoC sender failed to consume returned credits");
  }
}

void Terminal::on_tick() {
  auto tx = tx_.advance(injection());
  auto rx = rx_.advance(ejection());
  transfer(tx, rx);
}

void Sample::capture(const Terminal& terminal) {
  input = terminal.injection();
  transmitted = terminal.tx().signals(input);
  arrivals = terminal.ejection();
  received = terminal.rx().signals(arrivals);
  link = terminal.link();
}

Duplex::Duplex(const std::string& name, const Geometry& geometry,
               const std::array<Setup, 2>& endpoints, uint32_t delay) {
  slots(delay);
  for (const auto& setup : endpoints) {
    setup.validate(geometry);
  }
  for (size_t i = 0; i < nodes_.size(); ++i) {
    nodes_[i] = Terminal::Create(name + std::to_string(i), geometry, endpoints[i], delay);
  }
  nodes_[0]->outbound.connect(nodes_[1]->inbound);
  nodes_[1]->outbound.connect(nodes_[0]->inbound);
}

bool Duplex::busy() const {
  return nodes_[0]->busy() || nodes_[1]->busy();
}

bool Duplex::balanced() const {
  for (const auto& node : nodes_) {
    for (size_t c = 0; c < virtual_channels; ++c) {
      if (node->tx().credits(c) != node->depth()) {
        return false;
      }
    }
  }
  return true;
}

} // namespace vortex::b2::noc

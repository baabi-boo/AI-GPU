// SPDX-License-Identifier: Apache-2.0
#include "network.h"

#include "b2/noc/coherence.h"

namespace vortex::b2::noc {

namespace {

template <typename T>
std::optional<T> consume(SimChannel<T>& input) {
  if (input.empty()) {
    return {};
  }
  auto item = input.peek();
  input.pop();
  return item;
}

} // namespace

void TreeTiming::validate() const {
  channel_capacity(capacity);
  if (!latency || latency > 64) {
    throw std::invalid_argument("invalid collective link delay");
  }
}

TreeSite::TreeSite(const SimContext& context, const std::string& name,
                   const Geometry& geometry, uint32_t node, const TreeTiming& timing)
    : SimObject(context, name)
    , configuration(this, channel_capacity(timing.capacity))
    , contributions(this, timing.capacity)
    , incoming(this, timing.capacity)
    , outgoing(this, timing.capacity)
    , timing_(timing)
    , engine_(geometry, node) {
  timing_.validate();
  configuration.set_registered_ready(true);
  contributions.set_registered_ready(true);
  incoming.set_registered_ready(true);
  outgoing.set_registered_ready(true);
}

void TreeSite::on_reset() {
  engine_.reset();
  stalls_ = 0;
}

void TreeSite::on_tick() {
  TreeInput input;
  input.die = timing_.die;
  input.configure = consume(configuration);
  input.local = consume(contributions);
  input.network = consume(incoming);
  input.ready = !outgoing.full();
  const auto& held = engine_.output();
  if (held.valid) {
    if (!input.ready) {
      ++stalls_;
    } else if (!outgoing.try_send(*held.held, timing_.latency)) {
      throw std::logic_error("inconsistent collective output readiness");
    }
  }
  engine_.advance(input);
}

TreeBus::TreeBus(const SimContext& context, const std::string& name,
                 const Geometry& geometry, const TreeTiming& timing)
    : SimObject(context, name)
    , sources(this, geometry.size(), timing.capacity)
    , targets(this, geometry.size(), timing.capacity)
    , geometry_(geometry)
    , latency_(timing.latency) {
  timing.validate();
}

void TreeBus::on_reset() {
  next_ = 0;
  blocked_ = 0;
  last_.reset();
}

uint16_t TreeBus::recipients(uint32_t node, const Header& h) const {
  if (h.form != Form::single || h.network != Network::request || geometry_.index(h.source) != node
      || h.operation != static_cast<unsigned>(Operation::tensor_reduction)
      || h.multicast != bool(h.id & 128)) {
    throw std::logic_error("invalid collective transport header");
  }
  if (!h.multicast) {
    return 1u << geometry_.index(h.destination);
  }
  if (h.receivers >> geometry_.size()) {
    throw std::logic_error("collective recipients exceed topology");
  }
  auto op = static_cast<Collective>((h.id >> 4) & 3);
  return op == Collective::reduce_scatter ? 0 : h.receivers;
}

bool TreeBus::available(uint16_t mask) const {
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    if ((mask & (1u << n)) && targets[n].full()) {
      return false;
    }
  }
  return true;
}

void TreeBus::on_tick() {
  last_.reset();
  for (uint32_t i = 0; i < geometry_.size(); ++i) {
    auto n = (next_ + i) % geometry_.size();
    if (sources[n].empty()) {
      continue;
    }
    const auto& flit = sources[n].peek();
    auto mask = recipients(n, flit.header);
    if (!available(mask)) {
      ++blocked_;
      continue;
    }
    for (uint32_t target = 0; target < geometry_.size(); ++target) {
      if ((mask & (1u << target)) && !targets[target].try_send(flit, latency_)) {
        throw std::logic_error("lost collective fanout reservation");
      }
    }
    last_ = Distribution{n, mask, flit};
    sources[n].pop();
    next_ = (n + 1) % geometry_.size();
    return;
  }
}

Forest::Forest(const std::string& name, const Geometry& geometry, const TreeTiming& timing)
    : geometry_(geometry) {
  timing.validate();
  bus_ = TreeBus::Create(name + ".bus", geometry, timing);
  for (uint32_t i = 0; i < geometry_.size(); ++i) {
    auto site = TreeSite::Create(name + ".site" + std::to_string(i), geometry, i, timing);
    site->outgoing.bind(&bus_->sources[i]);
    bus_->targets[i].bind(&site->incoming);
    nodes_[i] = std::move(site);
  }
}

TreeSite& Forest::operator[](uint32_t node) const {
  if (node >= geometry_.size()) {
    throw std::out_of_range("invalid collective site");
  }
  return *nodes_[node];
}

bool Forest::busy() const {
  for (uint32_t n = 0; n < geometry_.size(); ++n) {
    const auto& engine = nodes_[n]->engine();
    if (engine.output().valid || engine.flags().active) {
      return true;
    }
  }
  return false;
}

} // namespace vortex::b2::noc

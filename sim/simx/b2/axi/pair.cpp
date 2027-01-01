// SPDX-License-Identifier: Apache-2.0
#include "pair.h"

#include <stdexcept>

namespace vortex::b2::axi {

namespace {

hbm::Ownership physical(const hbm::Layout& layout) {
  const auto& g = layout.geometry();
  if (g.channels != 2 || g.banks != 8 || g.groups != 4 || g.row_bits != 15
      || g.column_bits != 6 || g.slots != 8 || g.tag_bits != 8 || g.generation_bits != 3) {
    throw std::invalid_argument("AXI pair requires the two-channel 2 GiB geometry");
  }
  return hbm::Ownership(layout, {endpoints, 8, 8});
}

} // namespace

Pair::Pair(const hbm::Layout& layout, const hbm::Timing& timing)
    : memory_(physical(layout), timing)
    , clients_(endpoints) {}

void Pair::reset() {
  coordinator_.reset();
  for (auto& port : ports_) {
    port.reset();
  }
  memory_.reset();
}

bool Pair::busy() const {
  return !coordinator_.ready() || ports_[0].busy() || ports_[1].busy()
      || memory_.guard().stats().live || memory_.controller().stats().live;
}

PortsArray<Peer> Pair::peers() const {
  PortsArray<Peer> out;
  for (size_t i = 0; i < endpoints; ++i) {
    auto receipt = ports_[i].receipt();
    out[i] = {ports_[i].ready(), receipt.has_value(), receipt.value_or(Receipt{})};
  }
  return out;
}

Output Pair::signals(bool accept) const {
  Output out{};
  out.control = coordinator_.signals(accept, peers());
  for (size_t i = 0; i < endpoints; ++i) {
    out.ports[i] = ports_[i].signals(out.control.proposals[i].has_value());
  }
  out.guard_fault = memory_.guard().fault();
  return out;
}

void Pair::advance(const Input& input, const std::vector<hbm::Feedback>& channels) {
  auto bindings = peers();
  auto control = coordinator_.signals(input.control.accept, bindings);
  PortsArray<DrainInput> drivers;
  for (size_t i = 0; i < endpoints; ++i) {
    input.ports[i].validate();
    clients_[i] = {ports_[i].window().request(), true};
    drivers[i] = {input.ports[i], control.proposals[i], control.accept[i],
                  false, memory_.guard().result(i)};
  }
  auto admitted = memory_.advance(clients_, channels);
  if (admitted) {
    drivers[*admitted].guard_ready = true;
  }
  coordinator_.advance(input.control, bindings);
  for (size_t i = 0; i < endpoints; ++i) {
    ports_[i].advance(drivers[i]);
  }
}

} // namespace vortex::b2::axi

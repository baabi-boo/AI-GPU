// SPDX-License-Identifier: Apache-2.0
#include "device.h"

namespace vortex::b2::hbm {

GuardedDevice::GuardedDevice(const SimContext& context, const std::string& name,
                             const Layout& layout, const Timing& timing,
                             uint32_t depth, const GuardConfig& config)
    : GuardedDevice(context, name, Ownership(layout, config), timing, depth) {}

GuardedDevice::GuardedDevice(const SimContext& context, const std::string& name,
                             const Ownership& ownership, const Timing& timing, uint32_t depth)
    : SimObject(context, name)
    , Physical(this, ownership.layout(), depth)
    , requests(this, ownership.config().clients, depth)
    , responses(this, ownership.config().clients, depth)
    , model_(ownership, timing)
    , inputs_(ownership.config().clients)
    , outputs_(ownership.config().clients) {}

Client GuardedDevice::input(uint32_t client) const {
  Client view;
  if (!requests[client].empty()) {
    view.access = requests[client].peek();
  }
  view.ready = !responses[client].full();
  return view;
}

void GuardedDevice::on_reset() {
  model_.reset();
}

void GuardedDevice::on_tick() {
  for (uint32_t c = 0; c < inputs_.size(); ++c) {
    inputs_[c] = input(c);
    outputs_[c] = inputs_[c].ready ? model_.guard().result(c) : std::nullopt;
  }
  auto accepted = model_.advance(inputs_, collect(model_.controller()));
  if (accepted) {
    requests[*accepted].pop();
  }
  for (uint32_t c = 0; c < outputs_.size(); ++c) {
    if (outputs_[c]) {
      responses[c].send(*outputs_[c]);
    }
  }
  transfer();
}

void GuardSample::capture(const GuardedDevice& device) {
  const auto& guard = device.view().guard();
  clients.resize(device.requests.size());
  results.resize(clients.size());
  for (uint32_t c = 0; c < clients.size(); ++c) {
    clients[c] = device.input(c);
    results[c] = guard.result(c);
  }
  admission = guard.admission(clients);
  fault = guard.fault();
  native.capture(device, device.view().controller(), guard.request(), true);
}

} // namespace vortex::b2::hbm

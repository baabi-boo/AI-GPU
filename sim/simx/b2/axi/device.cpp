// SPDX-License-Identifier: Apache-2.0
#include "device.h"

namespace vortex::b2::axi {

Device::Device(const SimContext& context, const std::string& name, const hbm::Layout& layout,
               const hbm::Timing& timing, uint32_t depth)
    : SimObject(context, name)
    , Physical(this, layout, depth)
    , proposals(this, depth)
    , receipts(this, depth)
    , writes(this, endpoints, depth)
    , data(this, endpoints, depth)
    , write_replies(this, endpoints, depth)
    , reads(this, endpoints, depth)
    , read_replies(this, endpoints, depth)
    , model_(layout, timing) {
  proposals.set_registered_ready(true);
  receipts.set_registered_ready(true);
}

void Device::on_reset() {
  model_.reset();
}

Input Device::input() const {
  Input snapshot;
  if (!proposals.empty()) {
    snapshot.control.proposal = proposals.peek();
  }
  snapshot.control.accept = !receipts.full();
  for (size_t i = 0; i < endpoints; ++i) {
    auto& host = snapshot.ports[i];
    if (!writes[i].empty()) {
      host.write = writes[i].peek();
    }
    if (!data[i].empty()) {
      host.data = data[i].peek();
    }
    if (!reads[i].empty()) {
      host.read = reads[i].peek();
    }
    host.accept_write = !write_replies[i].full();
    host.accept_read = !read_replies[i].full();
  }
  return snapshot;
}

void Device::on_tick() {
  auto offered = input();
  auto out = model_.signals(offered.control.accept);
  model_.advance(offered, collect(model_.memory().controller()));
  if (offered.control.proposal && out.control.ready) {
    proposals.pop();
  }
  if (out.control.response && offered.control.accept) {
    receipts.send(*out.control.response);
  }
  for (size_t i = 0; i < endpoints; ++i) {
    auto& upper = offered.ports[i];
    auto& lower = out.ports[i].host;
    if (upper.write && lower.write_ready) {
      writes[i].pop();
    }
    if (upper.data && lower.data_ready) {
      data[i].pop();
    }
    if (upper.read && lower.read_ready) {
      reads[i].pop();
    }
    if (lower.write && upper.accept_write) {
      write_replies[i].send(*lower.write);
    }
    if (lower.read && upper.accept_read) {
      read_replies[i].send(*lower.read);
    }
  }
  transfer();
}

void Sample::capture(const Device& device) {
  input = device.input();
  const auto& pair = device.view();
  output = pair.signals(input.control.accept);
  const auto& memory = pair.memory();
  native.capture(device, memory.controller(), memory.guard().request(), true);
}

} // namespace vortex::b2::axi

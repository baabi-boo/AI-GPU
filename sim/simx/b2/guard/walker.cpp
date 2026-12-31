// SPDX-License-Identifier: Apache-2.0
#include "walker.h"

namespace vortex::b2::hbm {

Walker::Walker(const SimContext& context, const std::string& name,
               const Ownership& ownership, uint32_t depth)
    : SimObject(context, name)
    , sweeps(this, channel_capacity(depth))
    , controls(this, depth)
    , foreground(this, depth)
    , summaries(this, depth)
    , requests(this, depth)
    , responses(this, depth)
    , patrol_(ownership) {
  sweeps.set_registered_ready(true);
  controls.set_registered_ready(true);
  foreground.set_registered_ready(true);
  summaries.set_registered_ready(true);
  requests.set_registered_ready(true);
  responses.set_registered_ready(true);
}

Walker::Ptr Walker::attach(const std::string& name, GuardedDevice& device,
                           uint32_t client, uint32_t depth) {
  require_unbound(device.requests[client]);
  require_unbound(device.responses[client]);
  auto walker = Walker::Create(name, device.view().guard().ownership(), depth);
  walker->requests.bind(&device.requests[client]);
  device.responses[client].bind(&walker->responses);
  return walker;
}

void Walker::on_reset() {
  patrol_.reset();
  busy_ = false;
}

void Walker::on_tick() {
  PatrolInput in;
  if (!foreground.empty()) {
    busy_ = foreground.peek();
    foreground.pop();
  }
  in.foreground = busy_;
  if (!sweeps.empty() && !patrol_.busy()) {
    in.sweep = sweeps.peek();
  }
  if (!controls.empty() && patrol_.control_ready()) {
    in.control = controls.peek();
  }
  if (!responses.empty()) {
    in.result = responses.peek();
  }

  // The walker consumes each matching scrub receipt immediately. The
  // subsequent summary handshake does not hold the guard's scrub slot.
  auto request = patrol_.port().request();
  in.admitted = request.has_value() && !requests.full();
  in.ready = !summaries.full();
  std::optional<Summary> output;
  if (auto receipt = patrol_.result()) {
    output = *receipt;
  }
  patrol_.advance(in);
  if (in.sweep) {
    sweeps.pop();
  }
  if (in.control) {
    controls.pop();
  }
  if (in.result) {
    responses.pop();
  }
  if (in.admitted) {
    requests.send(*request);
  }
  if (output && in.ready) {
    summaries.send(*output);
  }
}

} // namespace vortex::b2::hbm

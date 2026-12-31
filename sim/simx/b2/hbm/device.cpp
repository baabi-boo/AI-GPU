// SPDX-License-Identifier: Apache-2.0
#include "device.h"

namespace vortex::b2::hbm {

Device::Device(const SimContext& context, const std::string& name, const Layout& layout,
               const Timing& timing, uint32_t depth)
    : SimObject(context, name)
    , requests(this, channel_capacity(depth))
    , responses(this, depth)
    , commands(this, layout.geometry().channels, depth)
    , completions(this, layout.geometry().channels, depth)
    , model_(layout, timing)
    , inputs_(layout.geometry().channels)
    , transfers_(layout.geometry().channels) {
  requests.set_registered_ready(true);
  responses.set_registered_ready(true);
}

void Device::on_reset() {
  model_.reset();
}

void Device::on_tick() {
  bool response_ready = !responses.full();
  auto response = model_.response();
  for (uint32_t c = 0; c < commands.size(); ++c) {
    auto& in = inputs_[c];
    in.ready = !commands[c].full();
    transfers_[c] = in.ready ? model_.command(c) : std::nullopt;
    in.completion.reset();
    if (!completions[c].empty()) {
      in.completion = completions[c].peek();
    }
  }

  auto request = requests.empty() ? nullptr : &requests.peek();
  if (model_.advance(request, response_ready, inputs_)) {
    requests.pop();
  }
  if (response && response_ready) {
    responses.send(*response);
  }
  for (size_t c = 0; c < commands.size(); ++c) {
    if (inputs_[c].completion) {
      completions[c].pop();
    }
    if (transfers_[c]) {
      commands[c].send(*transfers_[c]);
    }
  }
}

Backing::Backing(const SimContext& context, const std::string& name, Media media, uint32_t depth)
    : SimObject(context, name)
    , commands(this, channel_capacity(depth))
    , completions(this, depth)
    , media_(std::move(media)) {
  commands.set_registered_ready(true);
  completions.set_registered_ready(true);
}

void Backing::on_reset() {
  media_.reset();
}

void Backing::on_tick() {
  auto command = commands.empty() ? nullptr : &commands.peek();
  bool sent = false;
  if (auto response = media_.completion()) {
    sent = completions.try_send(*response);
  }
  if (media_.advance(command, sent)) {
    commands.pop();
  }
}

Stack::Stack(const std::string& name, const StackConfig& config) {
  Layout layout(config.geometry);
  config.timing.validate(config.geometry.banks);
  channel_capacity(config.depth);
  uint32_t count = config.geometry.channels;
  std::vector<std::vector<Seed>> seeds(count);
  std::vector<std::vector<Fault>> faults(count);
  for (const auto& seed : config.image) {
    seeds[layout.channel(seed.address)].push_back(seed);
  }
  for (const auto& fault : config.faults) {
    faults[layout.channel(fault.address)].push_back(fault);
  }

  // Reject every malformed image before registering a partial topology.
  std::vector<Media> media;
  media.reserve(count);
  for (uint32_t c = 0; c < count; ++c) {
    media.emplace_back(layout, c, config.service, seeds[c], faults[c]);
  }

  device_ = Device::Create(name, layout, config.timing, config.depth);
  backings_.reserve(count);
  for (uint32_t c = 0; c < count; ++c) {
    auto port = Backing::Create(name + ".media" + std::to_string(c), std::move(media[c]), config.depth);
    device_->commands[c].bind(&port->commands);
    port->completions.bind(&device_->completions[c]);
    backings_.push_back(std::move(port));
  }
}

bool Stack::pending_data() const {
  if (device_->view().stats().live) {
    return true;
  }
  for (const auto& backing : backings_) {
    if (backing->view().pending()) {
      return true;
    }
  }
  return false;
}

} // namespace vortex::b2::hbm

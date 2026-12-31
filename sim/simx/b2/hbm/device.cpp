// SPDX-License-Identifier: Apache-2.0
#include "device.h"

namespace vortex::b2::hbm {

Physical::Physical(SimObjectBase* owner, const Layout& layout, uint32_t depth)
    : commands(owner, layout.geometry().channels, depth)
    , completions(owner, layout.geometry().channels, depth)
    , inputs_(layout.geometry().channels)
    , transfers_(layout.geometry().channels) {}

Feedback Physical::feedback(uint32_t channel) const {
  Feedback input;
  input.ready = !commands[channel].full();
  if (!completions[channel].empty()) {
    input.completion = completions[channel].peek();
  }
  return input;
}

const std::vector<Feedback>& Physical::collect(const Controller& controller) {
  for (uint32_t c = 0; c < commands.size(); ++c) {
    inputs_[c] = feedback(c);
    transfers_[c] = inputs_[c].ready ? controller.command(c) : std::nullopt;
  }
  return inputs_;
}

void Physical::transfer() {
  for (size_t c = 0; c < commands.size(); ++c) {
    if (inputs_[c].completion) {
      completions[c].pop();
    }
    if (transfers_[c]) {
      commands[c].send(*transfers_[c]);
    }
  }
}

Device::Device(const SimContext& context, const std::string& name, const Layout& layout,
               const Timing& timing, uint32_t depth)
    : SimObject(context, name)
    , Physical(this, layout, depth)
    , requests(this, depth)
    , responses(this, depth)
    , model_(layout, timing) {
  requests.set_registered_ready(true);
  responses.set_registered_ready(true);
}

void Device::on_reset() {
  model_.reset();
}

void Device::on_tick() {
  bool response_ready = !responses.full();
  auto response = model_.response();
  auto request = requests.empty() ? nullptr : &requests.peek();
  if (model_.advance(request, response_ready, collect(model_))) {
    requests.pop();
  }
  if (response && response_ready) {
    responses.send(*response);
  }
  transfer();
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

std::vector<Media> StackConfig::prepare_media() const {
  Layout layout(geometry);
  timing.validate(geometry.banks);
  channel_capacity(depth);
  uint32_t count = geometry.channels;
  std::vector<std::vector<Seed>> images(count);
  std::vector<std::vector<Fault>> triggers(count);
  for (const auto& seed : image) {
    images[layout.channel(seed.address)].push_back(seed);
  }
  for (const auto& fault : faults) {
    triggers[layout.channel(fault.address)].push_back(fault);
  }

  // Reject every malformed image before registering a partial topology.
  std::vector<Media> media;
  media.reserve(count);
  for (uint32_t c = 0; c < count; ++c) {
    media.emplace_back(layout, c, service, images[c], triggers[c]);
  }
  return media;
}

} // namespace vortex::b2::hbm

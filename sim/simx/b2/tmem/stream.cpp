// SPDX-License-Identifier: Apache-2.0
#include "stream.h"

namespace vortex::b2::tmem {

void StreamActivity::sample(bool offered, bool accepted_now, bool valid, bool ready, bool busy) {
  ++cycles;
  accepted += accepted_now;
  delivered += valid && ready;
  held_input += offered && !accepted_now;
  held_output += valid && !ready;
  occupied += busy;
}

TransformStream::TransformStream(const SimContext& context, const std::string& name, uint32_t depth)
    : SimObject(context, name)
    , requests(this, channel_capacity(depth))
    , results(this, depth) {
  requests.set_registered_ready(true);
  results.set_registered_ready(true);
}

void TransformStream::on_reset() {
  model_.reset();
  activity_ = {};
}

void TransformStream::on_tick() {
  auto input = requests.empty() ? nullptr : &requests.peek();
  bool ready = !results.full();
  bool valid = model_.valid();
  bool busy = model_.busy();
  auto output = model_.output();
  bool accepted = model_.advance(input, ready);
  activity_.sample(input != nullptr, accepted, valid, ready, busy);
  if (accepted) {
    requests.pop();
  }
  if (valid && ready) {
    results.send(output);
  }
}

MapStream::MapStream(const SimContext& context, const std::string& name, uint32_t depth)
    : SimObject(context, name)
    , requests(this, channel_capacity(depth))
    , results(this, depth) {
  requests.set_registered_ready(true);
  results.set_registered_ready(true);
}

void MapStream::on_reset() {
  model_.reset();
  occupied_ = false;
  activity_ = {};
}

void MapStream::on_tick() {
  bool offered = !requests.empty();
  bool ready = !results.full();
  bool accepted = offered && (!occupied_ || ready);
  activity_.sample(offered, accepted, occupied_, ready, occupied_);
  if (ready && occupied_) {
    results.send(model_.registered());
    occupied_ = false;
  }
  if (accepted) {
    model_.advance(requests.peek());
    requests.pop();
    occupied_ = true;
  }
}

} // namespace vortex::b2::tmem

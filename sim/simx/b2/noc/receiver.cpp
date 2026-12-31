// SPDX-License-Identifier: Apache-2.0
#include "receiver.h"

namespace vortex::b2::noc {

namespace {

constexpr size_t escape = static_cast<unsigned>(Network::escape);

size_t queue_for(const Flit& flit) {
  auto queue = static_cast<unsigned>(flit.header.network);
  return queue <= escape ? queue : static_cast<unsigned>(Network::response);
}

size_t classify(const Header& header) {
  if (header.multicast) {
    return static_cast<unsigned>(Network::snoop);
  }
  if (header.form == Form::head || header.form == Form::tail) {
    return static_cast<unsigned>(carries_data(static_cast<Operation>(header.operation))
                                 ? Network::request : Network::data);
  }
  return static_cast<unsigned>(Network::response);
}

std::optional<Decoded> recover(const Link& input) {
  if (!input) {
    return {};
  }
  return decode(*input);
}

} // namespace

Receiver::Receiver(const Geometry& geometry) {
  for (auto& queue : queues_) {
    queue = RingQueue<Flit>(geometry.depth() >= 8 ? 8 : 4);
  }
}

void Receiver::reset() {
  bridge_.reset();
  for (auto& queue : queues_) {
    queue.clear();
  }
  native_lock_.fill(false);
  prefer_escape_.fill(false);
  escape_lock_.reset();
  overflow_ = false;
  alert_ = false;
  correctable_ = 0;
  uncorrectable_ = 0;
  ejected_ = 0;
  stats_ = {};
}

bool Receiver::busy() const {
  if (bridge_.partial() || escape_lock_) {
    return true;
  }
  for (auto locked : native_lock_) {
    if (locked) {
      return true;
    }
  }
  for (const auto& queue : queues_) {
    if (!queue.empty()) {
      return true;
    }
  }
  return false;
}

Receiver::Selection Receiver::select() const {
  Selection result;
  if (!queues_[escape].empty()) {
    result.target = escape_lock_.value_or(classify(queues_[escape].front().header));
  }
  for (size_t c = 0; c < virtual_networks; ++c) {
    bool present = !queues_[c].empty();
    if (result.target == c && !native_lock_[c]) {
      result.contention = present && !escape_lock_;
      if (escape_lock_ || !present || prefer_escape_[c]) {
        result.links[c] = queues_[escape].front();
        result.escape = true;
        continue;
      }
    }
    if (present) {
      result.links[c] = queues_[c].front();
    }
  }
  return result;
}

Reception Receiver::output(const Selection& selection, const Decapsulation& result,
                           const std::optional<Decoded>& decoded) const {
  Reception out;
  out.host = result.messages;
  for (size_t c = 0; c < virtual_networks; ++c) {
    if (selection.links[c] && result.accepted[c]) {
      auto source = selection.target == c && selection.escape ? escape : c;
      out.credits |= 1u << source;
    }
  }
  out.corrected = decoded && decoded->corrected;
  out.uncorrectable = decoded && decoded->uncorrectable;
  out.alert = alert_ || out.uncorrectable;
  out.overflow = overflow_;
  out.correctable_count = correctable_;
  out.uncorrectable_count = uncorrectable_;
  out.ejected = ejected_;
  return out;
}

Reception Receiver::signals(const Ejection& input) const {
  auto selection = select();
  auto result = bridge_.signals(selection.links, input.ready);
  return output(selection, result, recover(input.incoming));
}

void Receiver::consume(const Selection& selection, uint8_t credits) {
  stats_.contended += selection.contention;
  if (selection.target) {
    size_t c = *selection.target;
    if ((credits >> escape) || ((credits >> c) & 1)) {
      prefer_escape_[c] = !prefer_escape_[c];
    }
    if (credits >> escape) {
      ++stats_.escape_service[c];
    }
  }
  for (size_t c = 0; c < virtual_channels; ++c) {
    if (!((credits >> c) & 1)) {
      continue;
    }
    const auto& header = queues_[c].front().header;
    if (c == escape) {
      if (header.form == Form::head) {
        escape_lock_ = classify(header);
      } else if (header.ends()) {
        escape_lock_.reset();
      }
    } else if (header.form == Form::head) {
      native_lock_[c] = true;
    } else if (header.ends()) {
      native_lock_[c] = false;
    }
    ++stats_.returned[c];
    queues_[c].pop();
  }
}

void Receiver::account(const Decoded& decoded, bool full) {
  correctable_ += decoded.corrected;
  uncorrectable_ += decoded.uncorrectable;
  alert_ |= decoded.uncorrectable;
  ++ejected_;
  auto queue = queue_for(decoded.flit);
  if (full) {
    overflow_ = true;
    ++stats_.dropped[queue];
  } else {
    queues_[queue].push(decoded.flit);
  }
}

Reception Receiver::advance(const Ejection& input) {
  auto decoded = recover(input.incoming);
  bool full = decoded && queues_[queue_for(decoded->flit)].full();
  auto selection = select();
  auto result = bridge_.advance(selection.links, input.ready);
  auto out = output(selection, result, decoded);
  consume(selection, out.credits);
  if (decoded) {
    // A concurrent pop does not free a slot until the next edge.
    account(*decoded, full);
  }
  return out;
}

} // namespace vortex::b2::noc

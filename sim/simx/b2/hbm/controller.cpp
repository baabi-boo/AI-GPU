// SPDX-License-Identifier: Apache-2.0
#include "controller.h"
#include "b2/secded.h"

#include <algorithm>
#include <stdexcept>

namespace vortex::b2::hbm {

Controller::Controller(const Layout& layout, const Timing& timing)
    : layout_(layout) {
  const auto& shape = layout.geometry();
  ports_.reserve(shape.channels);
  for (uint32_t c = 0; c < shape.channels; ++c) {
    ports_.push_back({Scheduler(layout, timing), std::vector<Slot>(shape.slots)});
  }
}

void Controller::reset() {
  for (auto& port : ports_) {
    port.scheduler.reset();
    std::fill(port.slots.begin(), port.slots.end(), Slot{});
    port.stats = {};
    port.live = 0;
  }
  cursor_ = response_index_ = 0;
  response_.reset();
  stats_ = {};
}

Controller::Offer Controller::inspect(const Request& request) const {
  layout_.check(request);
  uint32_t c = layout_.channel(request.address);
  auto count = layout_.geometry().slots;
  Offer result{Admission::full, c, count};
  for (uint32_t p = 0; p < ports_.size(); ++p) {
    const auto& port = ports_[p];
    if (p != c && !port.live) {
      continue;
    }
    for (uint32_t s = 0; s < count; ++s) {
      const auto& slot = port.slots[s];
      if (slot.state != Phase::free) {
        if (slot.response.tag == request.tag) {
          return {Admission::duplicate, c, count};
        }
      } else if (p == c && result.slot == count) {
        result.slot = s;
      }
    }
  }
  if (result.slot < count && (fault(c) || ports_[c].scheduler.ready())) {
    result.status = Admission::ready;
  }
  return result;
}

Admission Controller::admission(const Request& request) const {
  return inspect(request).status;
}

std::optional<Command> Controller::command(uint32_t channel) const {
  const auto& port = ports_.at(channel);
  const auto& offered = port.scheduler.command();
  if (!offered) {
    return {};
  }
  Command result{offered->op, offered->location};
  if (transfers_data(result.op)) {
    const auto& slot = port.slots[offered->slot];
    result.token = layout_.token(slot.generation, offered->slot);
    if (result.op == Operation::write) {
      result.payload = slot.payload;
    }
  }
  return result;
}

void Controller::retire() {
  auto count = layout_.geometry().slots;
  auto& port = ports_[response_index_ / count];
  auto& slot = port.slots[response_index_ % count];
  if (slot.state != Phase::complete) {
    throw std::logic_error("HBM response lost its reservation");
  }
  slot.state = Phase::free;
  ++port.stats.delivered;
  port.stats.failed_responses += slot.response.error;
  port.stats.max_response_latency =
      std::max(port.stats.max_response_latency, stats_.cycles - slot.admitted);
  --stats_.live;
  --port.live;
  response_.reset();
}

void Controller::select_response() {
  auto count = layout_.geometry().slots;
  size_t total = ports_.size() * count;
  for (size_t offset = 0; offset < total; ++offset) {
    size_t index = (cursor_ + offset) % total;
    const auto& slot = ports_[index / count].slots[index % count];
    if (slot.state == Phase::complete) {
      response_index_ = index;
      response_ = slot.response;
      cursor_ = (index + 1) % total;
      return;
    }
  }
}

void Controller::issue(uint32_t channel, const Selected& command) {
  Slot& slot = ports_[channel].slots[command.slot];
  if (slot.state != Phase::queued || slot.response.write != (command.op == Operation::write)) {
    throw std::logic_error("HBM command has no matching reservation");
  }
  slot.state = Phase::issued;
}

void Controller::complete(uint32_t channel, const Completion& completion,
                          std::optional<uint32_t> issued, bool faulted) {
  Port& port = ports_[channel];
  const auto index = layout_.slot(completion.token);
  const auto generation = layout_.generation(completion.token);
  if (index >= port.slots.size() || port.slots[index].state != Phase::issued
      || port.slots[index].generation != generation) {
    ++port.stats.invalid_completions;
    return;
  }

  auto& slot = port.slots[index];
  auto& response = slot.response;
  slot.state = Phase::complete;
  ++port.stats.completions;
  port.stats.coincident_completions += issued && *issued == index;
  port.stats.media_errors += completion.error;
  response.error = completion.error || faulted;
  if (response.write || response.error) {
    return;
  }
  auto decoded = decode(completion.payload);
  if (decoded.failed_lanes) {
    ++port.stats.uncorrectable_beats;
    response.error = true;
    return;
  }
  response.data = decoded.data;
  response.corrected = decoded.corrected_lanes != 0;
  port.stats.corrected_beats += response.corrected;
}

void Controller::allocate(const Offer& offer, const Request& request, bool faulted) {
  auto& port = ports_[offer.channel];
  auto& slot = port.slots[offer.slot];
  slot.admitted = stats_.cycles;
  slot.generation = layout_.next_generation(slot.generation);
  slot.state = faulted ? Phase::complete : Phase::queued;
  slot.response = {request.tag, request.write, false, faulted};
  slot.payload = request.write ? encode(request.data) : Codeword{};
  ++stats_.live;
  ++port.live;
  ++port.stats.accepted;
  port.stats.peak_slots = std::max<uint64_t>(port.stats.peak_slots, port.live);
  port.stats.rejected_on_fault += faulted;
}

void Controller::tick_port(uint32_t channel, const Feedback& feedback,
                           const Offer& offer, const Request* incoming) {
  auto& scheduler = ports_[channel].scheduler;
  bool faulted = fault(channel);
  std::optional<uint32_t> issued;
  const auto& cmd = scheduler.command();
  if (cmd && feedback.ready && transfers_data(cmd->op)) {
    issue(channel, *cmd);
    issued = cmd->slot;
  }

  // New faults affect admissions and column completions from the
  // following edge. Never match a return against a fresh reservation.
  if (feedback.completion) {
    complete(channel, *feedback.completion, issued, faulted);
  }

  Work work{};
  if (incoming) {
    allocate(offer, *incoming, faulted);
    work = {layout_.locate(incoming->address), offer.slot, incoming->write};
  }
  scheduler.advance(incoming && !faulted ? &work : nullptr, feedback.ready);
}

bool Controller::advance(const Request* request, bool response_ready,
                         const std::vector<Feedback>& feedback) {
  if (feedback.size() != ports_.size()) {
    throw std::invalid_argument("one HBM feedback input required per channel");
  }
  for (const auto& input : feedback) {
    if (input.completion) {
      layout_.check(*input.completion);
    }
  }

  Offer offer{Admission::full, 0, 0};
  if (request) {
    offer = inspect(*request);
    stats_.duplicates += offer.status == Admission::duplicate;
    ports_[offer.channel].stats.full_cycles += offer.status == Admission::full;
  }

  // Admission observes all old tags. Arbitration cannot see a slot
  // completing on this edge and must skip the just-retired response.
  if (response_ && !response_ready) {
    ++stats_.response_stalls;
  } else {
    if (response_) {
      retire();
    }
    if (stats_.live) {
      select_response();
    }
  }

  bool accepted = request && offer.status == Admission::ready;
  for (uint32_t c = 0; c < ports_.size(); ++c) {
    auto incoming = accepted && c == offer.channel ? request : nullptr;
    tick_port(c, feedback[c], offer, incoming);
  }
  ++stats_.cycles;
  return accepted;
}

} // namespace vortex::b2::hbm

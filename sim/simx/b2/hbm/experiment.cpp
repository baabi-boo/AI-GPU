// SPDX-License-Identifier: Apache-2.0
#include "experiment.h"

#include <algorithm>
#include "ringqueue.h"
#include <limits>
#include <map>
#include <stdexcept>

namespace vortex::b2::hbm {

void Sample::capture(const Device& device) {
  std::optional<Request> next;
  if (!device.requests.empty()) {
    next = device.requests.peek();
  }
  capture(device, device.view(), next, !device.responses.full());
}

void Sample::capture(const Physical& pins, const Controller& model,
                     const std::optional<Request>& offered, bool ready) {
  cycle = model.stats().cycles;
  request = offered;
  admission = model.admission(request.value_or(Request{}));
  response = model.response();
  response_ready = ready;
  channels.resize(pins.commands.size());
  for (uint32_t c = 0; c < channels.size(); ++c) {
    auto& port = channels[c];
    port.input = pins.feedback(c);
    port.command = model.command(c);
    port.protocol_fault = model.protocol_fault(c);
    port.overdue = model.refresh_overdue(c);
  }
}

void Traffic::validate(const Layout& layout) const {
  if (!deadline || deadline > std::numeric_limits<uint64_t>::max() - UINT32_MAX) {
    throw std::invalid_argument("invalid HBM run horizon");
  }
  uint64_t earliest = 0;
  for (const auto& submission : submissions) {
    if (submission.release < earliest || submission.release >= deadline) {
      throw std::invalid_argument("unordered or out-of-range HBM release");
    }
    earliest = submission.release;
    layout.check(submission.request);
  }
  earliest = 0;
  for (const auto& pause : pauses) {
    if (pause.first < earliest || pause.first >= pause.end || pause.end > deadline) {
      throw std::invalid_argument("overlapping or out-of-range HBM sink pause");
    }
    earliest = pause.end;
  }
}

namespace {

bool same(const Response& expected, const Response& actual) {
  return expected.tag == actual.tag && expected.write == actual.write
      && expected.data == actual.data && expected.corrected == actual.corrected
      && expected.error == actual.error;
}

/// A tag becomes reusable at the controller response edge. The host
/// can still have older completions with that same tag in its FIFO.
class Ledger {
public:
  Ledger(const Traffic& traffic, Report& report, uint32_t capacity)
      : traffic_(traffic)
      , report_(report)
      , retired_(capacity) {
    report_.transfers.resize(traffic_.submissions.size());
  }

  bool finished() const {
    return received_ == traffic_.submissions.size();
  }

  void drive(Device& device, uint64_t cycle) {
    receive(device, cycle);
    if (sent_ == traffic_.submissions.size()) {
      return;
    }
    auto& next = traffic_.submissions[sent_];
    if (cycle < next.release) {
      return;
    }
    if (next.fence_before && sent_ != received_) {
      ++report_.fence_stalls;
      return;
    }
    if (device.requests.try_send(next.request)) {
      report_.transfers[sent_++].sent = cycle;
      report_.peak_outstanding = std::max<uint64_t>(report_.peak_outstanding, sent_ - received_);
    } else {
      ++report_.ingress_stalls;
    }
  }

  void record(const Sample& sample, uint64_t cycle) {
    if (sample.request && sample.admission == Admission::ready) {
      if (admitted_ >= sent_) {
        throw std::logic_error("HBM request not submitted by driver");
      }
      const auto& expected = traffic_.submissions[admitted_].request;
      const auto& actual = *sample.request;
      if (expected.tag != actual.tag || expected.address != actual.address
          || expected.write != actual.write || expected.data != actual.data) {
        throw std::logic_error("HBM ingress altered a request");
      }
      if (!live_.emplace(expected.tag, admitted_).second) {
        throw std::logic_error("live HBM tag admitted twice");
      }
      report_.transfers[admitted_++].admitted = cycle;
    }
    if (sample.response && sample.response_ready) {
      auto found = live_.find(sample.response->tag);
      if (found == live_.end()) {
        throw std::logic_error("retired an unknown HBM tag");
      }
      auto index = found->second;
      live_.erase(found);
      auto& life = report_.transfers[index];
      life.retired = cycle;
      life.response = *sample.response;
      if (life.response.write != traffic_.submissions[index].request.write
          || (life.response.error && life.response.corrected)
          || ((life.response.error || life.response.write) && life.response.data != Beat{})) {
        throw std::logic_error("inconsistent HBM response");
      }
      report_.reordered += index != received_ + retired_.size();
      if (retired_.full()) {
        throw std::logic_error("HBM egress exceeded its credits");
      }
      retired_.push(index);
      report_.failed += life.response.error;
      report_.corrected += life.response.corrected;
    }
  }

private:
  void receive(Device& device, uint64_t cycle) {
    const auto& pauses = traffic_.pauses;
    while (pause_ < pauses.size() && pauses[pause_].end <= cycle) {
      ++pause_;
    }
    if (device.responses.empty()) {
      return;
    }
    if (pause_ < pauses.size() && pauses[pause_].first <= cycle) {
      ++report_.sink_stalls;
      return;
    }
    if (retired_.empty()) {
      throw std::logic_error("HBM delivery without retirement");
    }
    auto& life = report_.transfers[retired_.front()];
    if (!same(life.response, device.responses.peek())) {
      throw std::logic_error("HBM egress altered a response");
    }
    device.responses.pop();
    retired_.pop();
    life.received = cycle;
    ++received_;
  }

  const Traffic& traffic_;
  Report& report_;
  std::map<uint32_t, size_t> live_;
  RingQueue<size_t> retired_;
  size_t pause_ = 0;
  size_t sent_ = 0;
  size_t admitted_ = 0;
  size_t received_ = 0;
};

} // namespace

Report simulate(Stack& stack, const Traffic& traffic, const Observer& observer) {
  auto& platform = SimPlatform::instance();
  auto& device = stack.controller();
  require_unbound(device.requests);
  require_unbound(device.responses);
  traffic.validate(device.view().layout());
  if (!platform.idle() || stack.pending_data()) {
    throw std::logic_error("HBM experiment needs a quiescent platform");
  }
  auto start = device.view().stats().cycles;
  if (start > std::numeric_limits<uint64_t>::max() - UINT32_MAX - traffic.deadline) {
    throw std::overflow_error("HBM run exceeds remaining clock range");
  }

  Report report;
  Ledger ledger(traffic, report, device.responses.capacity());
  Sample sample;
  for (uint64_t cycle = 0; cycle < traffic.deadline; ++cycle) {
    ledger.drive(device, cycle);
    if (ledger.finished() && !stack.pending_data() && platform.idle()) {
      report.elapsed = cycle;
      return report;
    }
    sample.capture(device);
    ledger.record(sample, cycle);
    if (observer) {
      observer(sample);
    }
    platform.tick();
  }
  throw std::runtime_error("HBM simulation exceeded cycle budget after "
                           + std::to_string(device.view().stats().cycles - start) + " edges");
}

} // namespace vortex::b2::hbm

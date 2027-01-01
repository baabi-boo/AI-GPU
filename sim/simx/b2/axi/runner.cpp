// SPDX-License-Identifier: Apache-2.0
#include "ledger.h"

#include <limits>

namespace vortex::b2::axi {

namespace {

using driver::Ledger;
using driver::Pauses;

bool same(const Grant& left, const Grant& right) {
  return left.begin == right.begin && left.end == right.end && left.enable == right.enable
      && left.read == right.read && left.write == right.write;
}

bool matches(const SetWindow& request, const Acknowledgement& response, Decision expected) {
  return response.target == request.target && response.receipt.tag == request.proposal.tag
      && response.receipt.status == expected;
}

class ManagementQueue {
public:
  ManagementQueue(const Program& program, Report& report, const Coordinator& coordinator)
      : changes_(program.changes)
      , report_(report)
      , pauses_(program.pauses) {
    report.changes.resize(changes_.size());
    for (size_t i = 0; i < endpoints; ++i) {
      expected_[i] = coordinator.grant(i);
    }
  }

  void drive(uint64_t cycle, Device& device) {
    if (!device.receipts.empty()) {
      if (pauses_.active(cycle)) {
        ++report_.receipt_stalls;
      } else {
        auto& reply = device.receipts.peek();
        if (received_ >= retired_ || !matches(changes_[received_].request, reply,
                                             report_.changes[received_].status)) {
          throw std::logic_error("AXI unowned configuration receipt");
        }
        report_.changes[received_++].timing.received = cycle;
        device.receipts.pop();
      }
    }
    if (sent_ < changes_.size() && changes_[sent_].release <= cycle) {
      if (device.proposals.full()) {
        ++report_.management_stalls;
      } else {
        device.proposals.send(changes_[sent_].request);
        report_.changes[sent_++].timing.sent = cycle;
      }
    }
  }

  void observe(uint64_t cycle, const Management& offer, const Control& out) {
    check_grants(out.grants);
    if (offer.proposal && out.ready) {
      const auto& packet = *offer.proposal;
      const auto& request = changes_.at(admitted_).request;
      if (admitted_ >= sent_ || request.target != packet.target
          || request.proposal.tag != packet.proposal.tag
          || !same(request.proposal.grant, packet.proposal.grant)) {
        throw std::logic_error("AXI configuration changed");
      }
      const auto& grant = request.proposal.grant;
      auto& record = report_.changes[admitted_++];
      record.timing.admitted = cycle;
      record.status = grant.conflicts(expected_[!request.target])
                    ? Decision::conflict : grant.decision();
    }
    if (out.response) {
      if (retired_ >= admitted_) {
        throw std::logic_error("AXI early configuration receipt");
      }
      auto& record = report_.changes[retired_];
      auto& request = changes_[retired_].request;
      if (!matches(request, *out.response, record.status)) {
        throw std::logic_error("AXI configuration result mismatch");
      }
      if (offer.accept) {
        if (record.status != Decision::conflict) {
          expected_[request.target] = record.status == Decision::installed
                                    ? request.proposal.grant : Grant{};
        }
        record.timing.retired = cycle;
        ++retired_;
      }
    }
  }

  void check_grants(const PortsArray<Grant>& grants) const {
    for (size_t i = 0; i < endpoints; ++i) {
      if (!same(expected_[i], grants[i])) {
        throw std::logic_error("AXI committed grant mismatch");
      }
    }
  }

  bool done() const {
    return received_ == changes_.size();
  }

private:
  const std::vector<Replacement>& changes_;
  Report& report_;
  Pauses pauses_;
  PortsArray<Grant> expected_;
  size_t sent_ = 0;
  size_t admitted_ = 0;
  size_t retired_ = 0;
  size_t received_ = 0;
};

class Source {
public:
  Source(const Port& port, Statistics& report)
      : report_(report)
      , reads_(port.reads, report.reads, false)
      , writes_(port.writes, report.writes, true) {}

  bool drive(uint64_t cycle, Device& device, size_t index) {
    reads_.receive(cycle, device.read_replies[index]);
    writes_.receive(cycle, device.write_replies[index]);
    reads_.offer(cycle, device.reads[index]);
    writes_.offer(cycle, device.writes[index]);
    writes_.payload(cycle, device.data[index]);
    return reads_.done() && writes_.done();
  }

  void observe(uint64_t cycle, const Offer& offer, const DrainOutput& out) {
    reads_.observe(cycle, offer, out.host);
    writes_.observe(cycle, offer, out.host);
    report_.open += out.open;
    report_.drain += !out.ready && (out.reading || out.writing);
    if (out.delivery) {
      ++report_.outcomes.at(static_cast<size_t>(out.delivery->status));
      report_.corrected += out.delivery->result.corrected;
    }
  }

private:
  Statistics& report_;
  Ledger reads_;
  Ledger writes_;
};

void validate(const Program& program, Stack& stack) {
  program.validate();
  auto& device = stack.controller();
  require_unbound(device.proposals);
  require_unbound(device.receipts);
  for (size_t i = 0; i < endpoints; ++i) {
    require_unbound(device.reads[i]);
    require_unbound(device.writes[i]);
    require_unbound(device.data[i]);
    require_unbound(device.read_replies[i]);
    require_unbound(device.write_replies[i]);
  }
  if (stack.pending_data() || !SimPlatform::instance().idle()) {
    throw std::logic_error("AXI execution needs a quiescent platform");
  }
  auto start = device.view().memory().controller().stats().cycles;
  if (start > std::numeric_limits<uint64_t>::max() - UINT32_MAX - program.deadline) {
    throw std::overflow_error("AXI execution exceeds remaining clock range");
  }
}

} // namespace

Report execute(Stack& stack, const Program& program, const Observer& observer) {
  validate(program, stack);
  Report report;
  auto& platform = SimPlatform::instance();
  auto& device = stack.controller();
  ManagementQueue management(program, report, device.view().coordinator());
  std::vector<Source> sources;
  sources.reserve(endpoints);
  for (size_t i = 0; i < endpoints; ++i) {
    sources.emplace_back(program.ports[i], report.ports[i]);
  }
  Sample sample;
  for (uint64_t cycle = 0; cycle < program.deadline; ++cycle) {
    management.drive(cycle, device);
    bool done = management.done();
    for (size_t i = 0; i < endpoints; ++i) {
      done &= sources[i].drive(cycle, device, i);
    }
    if (done && !stack.pending_data() && platform.idle()) {
      management.check_grants(device.view().signals(false).control.grants);
      report.elapsed = cycle;
      return report;
    }
    sample.capture(device);
    management.observe(cycle, sample.input.control, sample.output.control);
    for (size_t i = 0; i < endpoints; ++i) {
      sources[i].observe(cycle, sample.input.ports[i], sample.output.ports[i]);
    }
    if (observer) {
      observer(sample);
    }
    platform.tick();
  }
  throw std::runtime_error("AXI simulation exceeded its deadline");
}

} // namespace vortex::b2::axi

// SPDX-License-Identifier: Apache-2.0
#include "transfer.h"

#include "ringqueue.h"
#include <algorithm>
#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

namespace {

void validate_payload(const Transfer& transfer) {
  if (transfer.kind == Kind::write) {
    if (transfer.data.size() != transfer.bytes || (!transfer.enable.empty()
        && transfer.enable.size() != transfer.bytes)) {
      throw std::invalid_argument("mismatched guarded write payload");
    }
    for (auto lane : transfer.enable) {
      if (lane > 1) {
        throw std::invalid_argument("non-binary guarded write enable");
      }
    }
  } else if ((transfer.kind != Kind::read && transfer.kind != Kind::scrub)
             || !transfer.data.empty() || !transfer.enable.empty()) {
    throw std::invalid_argument("invalid guarded read or scrub transfer");
  }
}

} // namespace

void Program::validate(const Ownership& ownership) const {
  const auto& config = ownership.config();
  if (clients.size() != config.clients || !fragment_limit) {
    throw std::invalid_argument("invalid guarded driver size");
  }
  uint64_t remaining = fragment_limit;
  for (const auto& stream : clients) {
    if (!stream.credits || stream.credits > 256
        || stream.credits > (uint64_t{1} << config.client_bits)) {
      throw std::invalid_argument("invalid guarded driver credits");
    }
    Traffic{{}, stream.pauses, deadline}.validate(ownership.layout());
    uint64_t release = 0;
    uint64_t earliest = 0;
    for (const auto& transfer : stream.transfers) {
      Span span(ownership.layout(), transfer.address, transfer.bytes);
      validate_payload(transfer);
      if (span.count() > remaining || span.count() > std::vector<Delivery>{}.max_size()
          || (transfer.kind == Kind::read && transfer.bytes > Bytes{}.max_size())) {
        throw std::length_error("guarded simulation report too large");
      }
      remaining -= span.count();
      if (transfer.release < release || transfer.release >= deadline) {
        throw std::invalid_argument("invalid guarded transfer release");
      }
      release = transfer.release;
      earliest = std::max(earliest, release);
      if (span.count() > deadline - earliest) {
        throw std::invalid_argument("insufficient cycles to submit guarded program");
      }
      earliest += span.count();
    }
  }
}

namespace {

bool same(const Access& offered, const Access& expected) {
  return offered.kind == expected.kind && offered.address == expected.address
      && offered.tag == expected.tag && offered.strobe == expected.strobe && offered.data == expected.data;
}

bool same(const Result& received, const Result& expected) {
  return received.kind == expected.kind && received.tag == expected.tag
      && received.error == expected.error && received.corrected == expected.corrected
      && received.data == expected.data;
}

class Emitter {
public:
  Emitter(const Stream& stream, StreamReport& report, const Layout& layout)
      : stream_(stream)
      , report_(report)
      , credits_(stream.credits)
      , outstanding_(stream.credits) {
    for (uint32_t tag = 0; tag < stream.credits; ++tag) {
      credits_.push(tag);
    }
    report_.transfers.resize(stream.transfers.size());
    spans_.reserve(stream.transfers.size());
    for (size_t i = 0; i < stream.transfers.size(); ++i) {
      const auto& entry = stream.transfers[i];
      auto& span = spans_.emplace_back(layout, entry.address, entry.bytes);
      auto& result = report_.transfers[i];
      result.fragments.resize(span.count());
      if (entry.kind == Kind::read) {
        result.data.resize(entry.bytes);
      }
    }
  }

  bool finished() const {
    return next_ == spans_.size() && credits_.full();
  }

  void drive(uint64_t cycle, SimChannel<Access>& requests, SimChannel<Result>& responses) {
    receive(cycle, responses);
    if (next_ == spans_.size()) {
      return;
    }
    const auto& entry = stream_.transfers[next_];
    if (cycle < entry.release) {
      return;
    }
    if (!fragment_ && entry.drain_before && !credits_.full()) {
      ++report_.drain_stalls;
      return;
    }
    if (credits_.empty()) {
      ++report_.credit_stalls;
      return;
    }
    if (requests.full()) {
      ++report_.ingress_stalls;
      return;
    }
    submit(entry, cycle, requests);
  }

  void record(uint64_t cycle, const Client& input, bool admitted, const std::optional<Result>& output) {
    if (input.access) {
      auto& owner = lookup(input.access->tag, State::submitted);
      if (!same(*input.access, owner.access)) {
        throw std::logic_error("guarded ingress payload changed");
      }
      if (admitted) {
        delivery(owner).admitted = cycle;
        owner.state = State::admitted;
      }
    } else if (admitted) {
      throw std::logic_error("guarded ingress accepted an empty offer");
    }
    if (output) {
      auto& owner = lookup(output->tag, State::admitted);
      if (owner.access.kind != output->kind || (output->error && output->corrected)
          || ((output->error || output->kind != Kind::read) && output->data != Beat{})) {
        throw std::logic_error("invalid guarded client response");
      }
      if (input.ready) {
        delivery(owner).retired = cycle;
        owner.reply = *output;
        owner.state = State::retired;
      }
    }
  }

private:
  enum class State {
    idle,
    submitted,
    admitted,
    retired
  };

  struct Owner {
    size_t entry = 0;
    size_t fragment = 0;
    State state = State::idle;
    Access access{};
    Result reply{};
  };

  Owner& lookup(uint32_t tag, State expected) {
    if (tag >= outstanding_.size() || outstanding_[tag].state != expected) {
      throw std::logic_error("guarded transaction out of sequence");
    }
    return outstanding_[tag];
  }

  Delivery& delivery(const Owner& owner) {
    return report_.transfers[owner.entry].fragments[owner.fragment];
  }

  void submit(const Transfer& entry, uint64_t cycle, SimChannel<Access>& requests) {
    auto tag = credits_.front();
    auto& owner = lookup(tag, State::idle);
    auto& span = spans_[next_];
    owner.entry = next_;
    owner.fragment = fragment_;
    owner.state = State::submitted;
    if (entry.kind == Kind::write) {
      owner.access = span.write(fragment_, tag, entry.data, entry.enable);
    } else {
      owner.access = {entry.kind, span.locate(fragment_).beat, tag};
    }
    requests.send(owner.access);
    credits_.pop();
    auto& life = delivery(owner);
    life.tag = tag;
    life.submitted = cycle;
    ++report_.submitted;
    report_.peak_outstanding = std::max(report_.peak_outstanding, stream_.credits - credits_.size());
    if (++fragment_ == span.count()) {
      ++next_;
      fragment_ = 0;
    }
  }

  void receive(uint64_t cycle, SimChannel<Result>& responses) {
    auto& pauses = stream_.pauses;
    while (pause_ < pauses.size() && pauses[pause_].end <= cycle) {
      ++pause_;
    }
    if (responses.empty()) {
      return;
    }
    if (pause_ < pauses.size() && cycle >= pauses[pause_].first) {
      ++report_.sink_stalls;
      return;
    }
    const auto& result = responses.peek();
    auto& owner = lookup(result.tag, State::retired);
    if (!same(result, owner.reply)) {
      throw std::logic_error("guarded response changed after retirement");
    }
    auto& whole = report_.transfers[owner.entry];
    auto& part = delivery(owner);
    if (result.kind == Kind::read && !result.error) {
      spans_[owner.entry].unpack(owner.fragment, result.data, whole.data);
    }
    part.received = cycle;
    part.corrected = result.corrected;
    part.error = result.error;
    whole.corrected += result.corrected;
    whole.failed += result.error;
    ++report_.received;
    credits_.push(result.tag);
    owner.state = State::idle;
    responses.pop();
  }

  const Stream& stream_;
  StreamReport& report_;
  RingQueue<uint32_t> credits_;
  std::vector<Owner> outstanding_;
  std::vector<Span> spans_;
  size_t next_ = 0;
  size_t fragment_ = 0;
  size_t pause_ = 0;
};

} // namespace

Execution execute(GuardedStack& stack, const Program& program, const GuardObserver& observer) {
  auto& platform = SimPlatform::instance();
  auto& device = stack.controller();
  const auto& guard = device.view().guard();
  program.validate(guard.ownership());
  for (size_t c = 0; c < program.clients.size(); ++c) {
    require_unbound(device.requests[c]);
    require_unbound(device.responses[c]);
  }
  if (!platform.idle() || stack.pending_data()) {
    throw std::logic_error("guarded execution needs a quiescent platform");
  }
  if (guard.stats().cycles > std::numeric_limits<uint64_t>::max() - UINT32_MAX - program.deadline) {
    throw std::overflow_error("guarded execution exceeds remaining clock range");
  }

  Execution report;
  report.clients.resize(program.clients.size());
  std::vector<Emitter> sources;
  sources.reserve(program.clients.size());
  for (size_t c = 0; c < program.clients.size(); ++c) {
    sources.emplace_back(program.clients[c], report.clients[c], guard.ownership().layout());
  }
  GuardSample sample;
  for (uint64_t cycle = 0; cycle < program.deadline; ++cycle) {
    bool done = true;
    for (uint32_t c = 0; c < sources.size(); ++c) {
      sources[c].drive(cycle, device.requests[c], device.responses[c]);
      done &= sources[c].finished();
    }
    if (done && !stack.pending_data() && platform.idle()) {
      report.elapsed = cycle;
      return report;
    }
    sample.capture(device);
    for (uint32_t c = 0; c < sources.size(); ++c) {
      sources[c].record(cycle, sample.clients[c], sample.admission == c, sample.results[c]);
    }
    if (observer) {
      observer(sample);
    }
    platform.tick();
  }
  throw std::runtime_error("guarded simulation exceeded its deadline");
}

} // namespace vortex::b2::hbm

// SPDX-License-Identifier: Apache-2.0
#include "checked.h"

#include <stdexcept>

namespace vortex::b2::tmem {

void Command::validate() const {
  if (address >= kDepth) {
    throw std::out_of_range("command address outside tensor bank");
  }
  if (access != Access::Store && access != Access::Load && access != Access::Scrub) {
    throw std::invalid_argument("unknown tensor bank command");
  }
  if (access != Access::Store && (injection.enabled || enable != 0xff)) {
    throw std::invalid_argument("only stores support fault injection or byte masks");
  }
}

void CheckedBank::reset() {
  bank_.reset();
  phase_ = Phase::Idle;
  deferred_ = {};
  valid_ = false;
  result_ = {};
}

void CheckedBank::finish(bool written) {
  result_.written = written;
  result_.injected = written && result_.access == Access::Store && deferred_.injection.active();
  phase_ = Phase::Idle;
  valid_ = true;
}

void CheckedBank::record(const Decoded& read) {
  if (!read.valid) {
    throw std::logic_error("expected a bank response");
  }
  result_.status = read.status;
  result_.syndrome = read.syndrome;
  if (!read.uncorrectable() && result_.access == Access::Load) {
    result_.data = read.word.data;
  }
}

void CheckedBank::begin(const Command& input, BankRequest& request) {
  result_ = {};
  result_.access = input.access;
  result_.tag = input.tag;
  switch (input.access) {
  case Access::Load:
    request.a = {true, input.address};
    phase_ = Phase::Load;
    break;
  case Access::Store:
    deferred_ = {true, input.address, input.data, input.enable, input.injection};
    if (!input.enable || input.enable == 0xff) {
      request.write = deferred_;
      finish(input.enable != 0);
    } else {
      request.a = {true, input.address};
      phase_ = Phase::Probe;
    }
    break;
  case Access::Scrub:
    request.scrub = {true, input.address};
    phase_ = Phase::Scrub;
    break;
  }
}

void CheckedBank::progress(const BankView& state, BankRequest& request) {
  switch (phase_) {
  case Phase::Idle:
    break;
  case Phase::Load:
    record(state.a);
    finish(false);
    break;
  case Phase::Probe:
    record(state.a);
    if (result_.failed()) {
      finish(false);
    } else {
      request.write = deferred_;
      phase_ = Phase::Merge;
    }
    break;
  case Phase::Merge:
    if (state.commit.source != Source::Merge || state.auxiliary.uncorrectable()) {
      throw std::logic_error("preflight and merge disagree");
    }
    finish(true);
    break;
  case Phase::Scrub:
    if (!state.scrub_valid) {
      throw std::logic_error("expected a scrub response");
    }
    record(state.auxiliary);
    if (state.auxiliary.corrected()) {
      phase_ = Phase::Repair;
    } else {
      finish(false);
    }
    break;
  case Phase::Repair:
    if (!state.repairing()) {
      throw std::logic_error("expected a scrub writeback");
    }
    finish(true);
    break;
  }
}

CheckedEdge CheckedBank::advance(const Command* input, bool accept_result) {
  CheckedEdge edge;
  edge.accepted = input && ready(accept_result);
  if (edge.accepted) {
    input->validate();
  }
  if (accept_result) {
    valid_ = false;
  }
  if (edge.accepted) {
    begin(*input, edge.request);
  } else if (phase_ != Phase::Idle) {
    progress(bank_.observe({}), edge.request);
  }

  auto issued = bank_.advance(edge.request);
  if ((edge.request.write.valid && !issued.write_ready) ||
      (edge.request.scrub.valid && !issued.scrub_ready)) {
    throw std::logic_error("bank refused serialized access");
  }
  return edge;
}

CheckedStream::CheckedStream(const SimContext& context, const std::string& name, uint32_t depth)
    : SimObject(context, name)
    , requests(this, channel_capacity(depth))
    , results(this, depth) {
  requests.set_registered_ready(true);
  results.set_registered_ready(true);
}

void CheckedStream::on_reset() {
  engine_.reset();
}

void CheckedStream::on_tick() {
  bool ready = !results.full();
  bool output = engine_.valid();
  auto completion = engine_.result();
  auto command = requests.empty() ? nullptr : &requests.peek();
  auto edge = engine_.advance(command, ready);
  if (edge.accepted) {
    requests.pop();
  }
  if (output && ready) {
    results.send(completion);
  }
}

} // namespace vortex::b2::tmem

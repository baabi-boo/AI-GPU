// SPDX-License-Identifier: Apache-2.0
#include "patrol.h"

#include <limits>
#include <stdexcept>

namespace vortex::b2::hbm {

Patrol::Patrol(const Ownership& ownership)
    : port_(ownership)
    , beats_(static_cast<uint32_t>(ownership.layout().beats())) {}

void Patrol::reset() {
  port_.reset();
  phase_ = Phase::idle;
  run_ = {};
  summary_ = {};
  gap_ = 0;
  ticket_ = next_ticket_ = 0;
  pause_ = stop_ = false;
  stats_ = {};
}

uint32_t Patrol::elapsed_next() const {
  return summary_.elapsed == std::numeric_limits<uint32_t>::max()
       ? summary_.elapsed : summary_.elapsed + 1;
}

bool Patrol::paused() const {
  return phase_ == Phase::boundary && pause_ && !stop_ && elapsed_next() < run_.cycles
      && summary_.next < run_.end && summary_.attempted < run_.attempts;
}

const Summary* Patrol::result() const {
  return phase_ == Phase::summary ? &summary_ : nullptr;
}

ScrubInput Patrol::inputs(const PatrolInput& in) const {
  if (in.sweep && in.sweep->attempts >= beats_ * 2) {
    throw std::invalid_argument("scrub attempts exceed counter width");
  }
  if (in.control && static_cast<uint8_t>(in.control->action) > 3) {
    throw std::invalid_argument("scrub control exceeds wire width");
  }
  ScrubInput port;
  if (phase_ == Phase::grant || phase_ == Phase::revoke) {
    port.permit = Permit{phase_ == Phase::grant, ticket_, summary_.next >> 6};
  }
  if (phase_ == Phase::command) {
    port.command = ScrubCommand{run_.tag, ticket_, summary_.next};
  }
  port.admitted = in.admitted;
  port.result = in.result;
  return port;
}

bool Patrol::owned(const ScrubReceipt& receipt) const {
  return phase_ == Phase::response && receipt.command.tag == run_.tag
      && receipt.command.ticket == ticket_ && receipt.command.address == summary_.next;
}

void Patrol::start(const Sweep& sweep) {
  ++stats_.runs;
  run_ = sweep;
  summary_ = {};
  summary_.tag = sweep.tag;
  summary_.next = sweep.begin;
  pause_ = stop_ = false;
  gap_ = 0;
  if ((sweep.begin & 63) || (sweep.end & 63) || sweep.begin >= sweep.end
      || sweep.end > beats_ * 64 || !sweep.attempts || !sweep.cycles || !sweep.gap) {
    finish(Termination::bad_run);
  } else {
    phase_ = Phase::boundary;
  }
}

void Patrol::control(const Control& control) {
  if (control.tag != run_.tag || control.action == Action::reserved) {
    ++stats_.bad_controls;
  } else if (control.action == Action::stop) {
    stop_ = true;
  } else {
    pause_ = control.action == Action::pause;
  }
}

void Patrol::finish(Termination reason) {
  summary_.status = reason;
  phase_ = Phase::summary;
}

void Patrol::complete(const ScrubReceipt& receipt) {
  if (receipt.status == ScrubStatus::clean || receipt.status == ScrubStatus::repaired) {
    summary_.clean += receipt.status == ScrubStatus::clean;
    summary_.repaired += receipt.status == ScrubStatus::repaired;
    summary_.next += 64;
    gap_ = run_.gap;
    phase_ = Phase::boundary;
    return;
  }
  summary_.failure = receipt.status;
  if (receipt.status == ScrubStatus::media_error) {
    finish(Termination::media_error);
  } else {
    ++stats_.invalid_receipts;
    finish(Termination::protocol);
  }
}

std::optional<Termination> Patrol::termination() const {
  if (summary_.next == run_.end) {
    return Termination::done;
  }
  if (stop_) {
    return Termination::stopped;
  }
  if (summary_.elapsed >= run_.cycles) {
    return Termination::time_limit;
  }
  if (summary_.attempted >= run_.attempts) {
    return Termination::attempt_limit;
  }
  return {};
}

void Patrol::advance(const PatrolInput& input) {
  auto in = inputs(input);
  auto out = port_.outputs(in);
  if (out.receipt) {
    in.ready = owned(*out.receipt);
    stats_.invalid_receipts += !in.ready;
  }
  port_.advance(in);

  // Pacing uses old gap and new control. Control changes are visible
  // on their acceptance edge, including while a permit is installed.
  bool pacing = gap_ != 0;
  if (control_ready()) {
    stats_.paused_cycles += paused();
    summary_.elapsed = elapsed_next();
    if (pacing) {
      --gap_;
    }
    if (input.control) {
      control(*input.control);
    }
  }

  bool defer = pause_ || input.foreground || pacing;
  switch (phase_) {
  case Phase::idle:
    if (input.sweep) {
      start(*input.sweep);
    }
    break;
  case Phase::boundary:
    if (auto stop = termination()) {
      finish(*stop);
    } else if (!defer) {
      ticket_ = next_ticket_++;
      phase_ = Phase::grant;
    } else {
      stats_.gap_cycles += pacing;
      stats_.yielded_cycles += input.foreground;
    }
    break;
  case Phase::grant:
    if (out.permit_ready) {
      phase_ = Phase::armed;
    }
    break;
  case Phase::armed:
    phase_ = termination() || defer ? Phase::revoke : Phase::command;
    break;
  case Phase::revoke:
    if (out.permit_ready) {
      phase_ = Phase::boundary;
    }
    break;
  case Phase::command:
    if (out.command_ready) {
      ++summary_.attempted;
      phase_ = Phase::response;
    }
    break;
  case Phase::response:
    if (out.receipt && in.ready) {
      complete(*out.receipt);
    }
    break;
  case Phase::summary:
    if (input.ready) {
      phase_ = Phase::idle;
    } else {
      ++stats_.summary_stalls;
    }
    break;
  }
}

} // namespace vortex::b2::hbm

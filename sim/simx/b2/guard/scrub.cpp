// SPDX-License-Identifier: Apache-2.0
#include "scrub.h"

#include <stdexcept>

namespace vortex::b2::hbm {

ScrubPort::ScrubPort(const Ownership& ownership) {
  if (ownership.layout().address_bits() > 25) {
    throw std::invalid_argument("HBM scrub port aperture exceeds 2 GiB");
  }
  beats_ = static_cast<uint32_t>(ownership.layout().beats());
  auto width = ownership.config().client_bits;
  tag_mask_ = static_cast<uint32_t>((uint64_t{1} << width) - 1);
}

void ScrubPort::reset() {
  state_ = State::idle;
  permit_.reset();
  command_ = {};
  refusal_ = ScrubStatus::bad_permit;
  tag_ = owed_ = 0;
  poisoned_ = false;
  stats_ = {};
}

std::optional<Access> ScrubPort::request() const {
  if (state_ != State::offer) {
    return {};
  }
  return Access{Kind::scrub, command_.address >> 6, tag_, {}, 0};
}

bool ScrubPort::matches(const Result& result) const {
  return state_ == State::waiting && result.kind == Kind::scrub
      && result.tag == owed_ && result.data == Beat{} && !(result.error && result.corrected);
}

ScrubOutput ScrubPort::outputs(const ScrubInput& in) const {
  if (in.permit && in.permit->beat >= beats_) {
    throw std::invalid_argument("HBM scrub permit exceeds wire width");
  }
  if (in.result && (in.result->tag > tag_mask_ || static_cast<uint8_t>(in.result->kind) > 3)) {
    throw std::invalid_argument("HBM scrub echo exceeds wire width");
  }
  bool idle = state_ == State::idle;
  ScrubOutput out{idle, idle && !in.permit, true, request(), {}};
  if (state_ == State::local) {
    out.receipt = ScrubReceipt{command_, refusal_};
  } else if (in.result && matches(*in.result)) {
    auto status = ScrubStatus::clean;
    if (poisoned_) {
      status = ScrubStatus::protocol;
    } else if (in.result->error) {
      status = ScrubStatus::media_error;
    } else if (in.result->corrected) {
      status = ScrubStatus::repaired;
    }
    out.receipt = ScrubReceipt{command_, status};
    out.result_ready = in.ready;
  }
  return out;
}

void ScrubPort::accept(const ScrubCommand& command, bool foreign) {
  command_ = command;
  auto beat = command.address >> 6;
  bool aligned = !(command.address & 63) && beat < beats_;
  if (!aligned || !permit_ || command.ticket != permit_->ticket || beat != permit_->beat) {
    refusal_ = aligned ? ScrubStatus::bad_permit : ScrubStatus::bad_address;
    ++stats_.refused;
    state_ = State::local;
    return;
  }
  permit_.reset();
  poisoned_ = foreign;
  state_ = State::offer;
  ++stats_.attempts;
}

void ScrubPort::advance(const ScrubInput& in) {
  auto out = outputs(in);
  bool foreign = in.result && !matches(*in.result);
  if (foreign) {
    ++stats_.unowned;
    if (state_ == State::offer || state_ == State::waiting) {
      poisoned_ = true;
    }
  }
  stats_.response_stalls += out.receipt && !in.ready;
  switch (state_) {
  case State::idle:
    if (in.permit) {
      if (in.permit->enable) {
        permit_ = in.permit;
        ++stats_.grants;
      } else {
        permit_.reset();
        ++stats_.revocations;
      }
    } else if (in.command) {
      accept(*in.command, foreign);
    }
    break;
  case State::offer:
    if (in.admitted) {
      owed_ = tag_;
      tag_ = (tag_ + 1) & tag_mask_;
      state_ = State::waiting;
    } else {
      ++stats_.request_stalls;
    }
    break;
  case State::waiting:
  case State::local:
    if (out.receipt && in.ready) {
      state_ = State::idle;
    }
    break;
  }
}

} // namespace vortex::b2::hbm

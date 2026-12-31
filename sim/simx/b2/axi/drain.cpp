// SPDX-License-Identifier: Apache-2.0
#include "drain.h"

namespace vortex::b2::axi {

void Drain::reset() {
  *this = Drain{};
}

bool Drain::busy() const {
  return !ready() || write_ || read_ || remaining_ || bridge_.busy() || !window_.idle();
}

bool Drain::owns(const Receipt& receipt) const {
  return phase_ == Phase::wait && receipt.tag == candidate_.tag
      && candidate_.grant.enable == (receipt.status != Decision::revoked);
}

std::optional<Receipt> Drain::receipt() const {
  auto result = window_.receipt();
  if (result && !owns(*result)) {
    return std::nullopt;
  }
  return result;
}

DrainOutput Drain::signals(bool proposing) const {
  DrainOutput out{};
  out.ready = ready();
  out.open = out.ready && installed_ && !proposing;
  out.writing = write_.has_value();
  out.reading = read_.has_value();
  out.host = bridge_.signals();
  out.host.write_ready &= out.open && !out.writing;
  out.host.read_ready &= out.open && !out.reading;
  out.host.data_ready &= out.writing && remaining_;
  out.receipt = receipt();
  out.request = window_.request();
  out.delivery = window_.delivery();
  out.faults = {bridge_.fault(), window_.fault(), fault_};
  return out;
}

void Drain::track(const Offer& input, const Return& output) {
  if (input.write && output.write_ready) {
    write_ = input.write->id;
    remaining_ = input.write->beats();
  }
  if (input.data && output.data_ready) {
    --remaining_;
  }
  if (output.write && input.accept_write) {
    if (write_ != output.write->id || remaining_) {
      fault_ = true;
    } else {
      write_.reset();
    }
  }
  if (input.read && output.read_ready) {
    read_ = input.read->id;
  }
  if (output.read && input.accept_read) {
    if (read_ != output.read->id) {
      fault_ = true;
    } else if (output.read->last) {
      read_.reset();
    }
  }
}

void Drain::advance(const DrainInput& input) {
  input.host.validate();
  validate_reply(input.result);
  auto out = signals(input.proposal.has_value());
  WindowInput lower;
  if (phase_ == Phase::drain && !write_ && !read_ && !remaining_) {
    lower.proposal = candidate_;
  }
  lower.accept_receipt = out.receipt && input.accept_receipt;
  lower.access = bridge_.request();
  lower.accept_delivery = true;
  lower.guard_ready = input.guard_ready;
  lower.result = input.result;
  bool ready = window_.idle();
  if (window_.receipt() && !out.receipt) {
    fault_ = true;
  }
  if (out.ready && input.proposal) {
    candidate_ = *input.proposal;
    installed_ = false;
    phase_ = Phase::drain;
  } else if (lower.proposal && ready) {
    phase_ = Phase::wait;
  } else if (lower.accept_receipt) {
    installed_ = out.receipt->status == Decision::installed;
    phase_ = Phase::idle;
  }

  Offer host = input.host;
  if (!out.host.write_ready) {
    host.write.reset();
  }
  if (!out.host.read_ready) {
    host.read.reset();
  }
  if (!out.host.data_ready) {
    host.data.reset();
  }
  track(host, out.host);
  std::optional<Result> delivery;
  if (out.delivery) {
    delivery = out.delivery->result;
  }
  bridge_.advance(host, ready && !lower.proposal, delivery);
  window_.advance(lower);
}

} // namespace vortex::b2::axi

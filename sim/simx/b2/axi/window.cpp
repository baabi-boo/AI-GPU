// SPDX-License-Identifier: Apache-2.0
#include "window.h"

#include <stdexcept>

namespace vortex::b2::axi {

void Window::reset() {
  *this = Window{};
}

std::optional<Receipt> Window::receipt() const {
  if (phase_ != Phase::configure) {
    return std::nullopt;
  }
  return Receipt{candidate_.grant.decision(), candidate_.tag};
}

std::optional<Access> Window::request() const {
  if (phase_ != Phase::offer) {
    return std::nullopt;
  }
  Access offered = owner_;
  offered.tag = next_;
  if (offered.kind == Kind::read) {
    offered.data = {};
    offered.strobe = 0;
  }
  return offered;
}

std::optional<Delivery> Window::delivery() const {
  if (phase_ != Phase::deliver) {
    return std::nullopt;
  }
  return delivery_;
}

void Window::start(const Access& request, bool foreign) {
  auto status = grant_.classify(request);
  if (status == Outcome::okay && foreign) {
    status = Outcome::protocol;
  }
  owner_ = request;
  suspect_ = false;
  delivery_ = {status, {request.kind, request.tag, {}, false, status != Outcome::okay}};
  phase_ = status == Outcome::okay ? Phase::offer : Phase::deliver;
}

void Window::complete(const Result& result) {
  bool malformed = (result.error && result.corrected)
                || ((result.error || result.kind == Kind::write) && result.data != Beat{});
  fault_ |= malformed;
  if (suspect_ || malformed) {
    delivery_.status = Outcome::protocol;
    delivery_.result.error = true;
  } else if (result.error) {
    delivery_.status = Outcome::media;
    delivery_.result.error = true;
  } else {
    delivery_.result.data = result.data;
    delivery_.result.corrected = result.corrected;
  }
  phase_ = Phase::deliver;
}

void Window::advance(const WindowInput& input) {
  validate_reply(input.result);
  if (input.access && (input.access->tag > UINT8_MAX || input.access->address >= aperture / width
      || input.access->kind > Kind::invalid)) {
    throw std::out_of_range("unrepresentable client request");
  }
  // The guard owns a distinct token after, never on, its acceptance
  // edge. A foreign echo poisons that access but cannot release it.
  bool owned = input.result && phase_ == Phase::wait
            && input.result->tag == owed_ && input.result->kind == owner_.kind;
  bool foreign = input.result && !owned;
  fault_ |= foreign;
  switch (phase_) {
  case Phase::idle:
    if (input.proposal) {
      candidate_ = *input.proposal;
      phase_ = Phase::configure;
    } else if (input.access) {
      start(*input.access, foreign);
    }
    break;
  case Phase::configure:
    if (input.accept_receipt) {
      grant_ = candidate_.grant.decision() == Decision::installed ? candidate_.grant : Grant{};
      phase_ = Phase::idle;
    }
    break;
  case Phase::offer:
    suspect_ |= foreign;
    if (input.guard_ready) {
      owed_ = next_++;
      phase_ = Phase::wait;
    }
    break;
  case Phase::wait:
    suspect_ |= foreign;
    if (owned) {
      complete(*input.result);
    }
    break;
  case Phase::deliver:
    if (input.accept_delivery) {
      phase_ = Phase::idle;
    }
    break;
  }
}

} // namespace vortex::b2::axi

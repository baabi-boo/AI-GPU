// SPDX-License-Identifier: Apache-2.0
#include "axi.h"

#include <stdexcept>

namespace vortex::b2::axi {

Response Header::status() const {
  if (address >> 48 || size > 7 || burst > 3) {
    throw std::out_of_range("unrepresentable AXI header");
  }
  if (locked || burst != 1 || size != 6 || address % width) {
    return Response::slave;
  }
  if (address >= aperture) {
    return Response::decode;
  }
  uint32_t bytes = beats() * width;
  if (bytes > page) {
    return Response::slave;
  }
  uint64_t last = address + bytes - 1;
  if (last >= aperture) {
    return Response::decode;
  }
  if (last / page != address / page) {
    return Response::slave;
  }
  return Response::okay;
}

void Offer::validate() const {
  if (write) {
    write->status();
  }
  if (read) {
    read->status();
  }
}

void validate_reply(const std::optional<Result>& reply) {
  if (reply && (reply->tag > UINT8_MAX || reply->kind > Kind::invalid)) {
    throw std::out_of_range("unrepresentable AXI guard response");
  }
}

Decision Grant::decision() const {
  if (!enable) {
    return Decision::revoked;
  }
  if (begin % width || end % width || begin >= end || end > aperture) {
    return Decision::geometry;
  }
  if (!read && !write) {
    return Decision::permissions;
  }
  return Decision::installed;
}

bool Grant::conflicts(const Grant& peer) const {
  return decision() == Decision::installed && peer.decision() == Decision::installed
      && (write || peer.write) && begin < peer.end && peer.begin < end;
}

Outcome Grant::classify(const Access& request) const {
  if (request.kind != Kind::read && request.kind != Kind::write) {
    return Outcome::operation;
  }
  if (request.kind == Kind::read && request.strobe) {
    return Outcome::malformed;
  }
  if (decision() != Decision::installed) {
    return Outcome::no_window;
  }
  if (request.address < begin / width || request.address >= end / width) {
    return Outcome::outside;
  }
  if (!(request.kind == Kind::read ? read : write)) {
    return Outcome::permission;
  }
  return Outcome::okay;
}

} // namespace vortex::b2::axi

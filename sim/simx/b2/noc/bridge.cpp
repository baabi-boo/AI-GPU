// SPDX-License-Identifier: Apache-2.0
#include "bridge.h"

namespace vortex::b2::noc {

namespace {

constexpr unsigned request = static_cast<unsigned>(Network::request);
constexpr unsigned snoop = static_cast<unsigned>(Network::snoop);
constexpr unsigned response = static_cast<unsigned>(Network::response);
constexpr unsigned data = static_cast<unsigned>(Network::data);

bool begins(const Link& packet, bool assembling) {
  return packet && !assembling && packet->header.form == Form::head;
}

bool completes(const Link& packet, bool assembling) {
  if (!packet) {
    return false;
  }
  return assembling ? packet->header.ends() : packet->header.form == Form::single;
}

bool malformed(const Link& packet, bool assembling) {
  return packet && packet->header.starts() == assembling;
}

} // namespace

void Packetizer::reset() {
  request_.reset();
  response_.reset();
  cycles_ = 0;
}

Encapsulation Packetizer::signals(const Messages& offered, const Available& space,
                                  Placement placement) const {
  Encapsulation out;
  if (request_) {
    out.links[request] = formatter_.last(*request_, placement);
  } else if (offered.request) {
    out.links[request] = formatter_.first(*offered.request, placement);
  }
  out.acceptance.request = !request_ && space[request];
  if (offered.snoop) {
    out.links[snoop] = formatter_.first(*offered.snoop, placement);
  }
  out.acceptance.snoop = space[snoop];

  // Single responses drive a separate wire even while the shared
  // upper port owes a data tail. Expose this at the raw boundary.
  bool has_data = offered.response && carries_data(offered.response->op);
  if (offered.response && !has_data) {
    out.links[response] = formatter_.first(*offered.response, placement);
  }
  if (response_) {
    out.links[data] = formatter_.last(*response_, placement);
  } else if (has_data) {
    out.links[data] = formatter_.first(*offered.response, placement);
  }
  if (!response_) {
    out.acceptance.response = offered.response ? space[has_data ? data : response]
                                               : space[data] && space[response];
  }
  return out;
}

Encapsulation Packetizer::advance(const Messages& offered, const Available& space,
                                  Placement placement) {
  auto out = signals(offered, space, placement);
  if (request_ && space[request]) {
    request_.reset();
  } else if (out.acceptance.request && offered.request && carries_data(offered.request->op)) {
    request_ = offered.request;
  }
  if (response_ && space[data]) {
    response_.reset();
  } else if (out.acceptance.response && offered.response && carries_data(offered.response->op)) {
    response_ = offered.response;
  }
  cycles_ += out.acceptance.any(offered);
  return out;
}

void Assembly::reset() {
  *this = Assembly{};
}

Decapsulation Assembly::signals(const Links& links, Ready ready) const {
  Decapsulation out;
  auto& req = links[request];
  out.accepted[request] = true;
  if (completes(req, request_.has_value())) {
    if (request_) {
      auto& complete = out.messages.request.emplace(*request_);
      complete.data = req->payload;
      complete.poison |= req->header.poison;
    } else {
      out.messages.request = request_from(*req);
    }
    out.accepted[request] = ready.request;
  }
  if (links[snoop]) {
    out.messages.snoop = snoop_from(*links[snoop]);
  }
  out.accepted[snoop] = ready.snoop;

  auto& segment = links[data];
  bool complete = completes(segment, response_.has_value());
  bool use_data = complete && (!links[response] || prefer_data_);
  if (use_data) {
    if (response_) {
      auto& assembled = out.messages.response.emplace(*response_);
      assembled.data = segment->payload;
      assembled.poison |= segment->header.poison;
      assembled.uncorrectable |= segment->header.poison;
    } else {
      out.messages.response = response_from(*segment);
    }
  } else if (links[response]) {
    out.messages.response = response_from(*links[response]);
  }
  out.accepted[response] = !use_data && ready.response;
  out.accepted[data] = !complete || (use_data && ready.response);
  return out;
}

Decapsulation Assembly::advance(const Links& links, Ready ready) {
  auto out = signals(links, ready);
  auto& req = links[request];
  bool bad_request = malformed(req, request_.has_value());
  if (begins(req, request_.has_value())) {
    request_ = request_from(*req);
  } else if (request_ && (bad_request || (req && req->header.ends() && out.accepted[request]))) {
    request_.reset();
  }
  auto& segment = links[data];
  bool bad_response = malformed(segment, response_.has_value());
  bool complete = completes(segment, response_.has_value());
  if (begins(segment, response_.has_value())) {
    response_ = response_from(*segment);
  } else if (response_ && (bad_response || (complete && out.accepted[data]))) {
    response_.reset();
  }
  if (complete && links[response] && ready.response) {
    prefer_data_ = !prefer_data_;
  }
  fault_ |= bad_request || bad_response;
  cycles_ += ready.any(out.messages);
  return out;
}

} // namespace vortex::b2::noc

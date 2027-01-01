// SPDX-License-Identifier: Apache-2.0
#include "payload.h"
#include "protection.h"

namespace vortex::b2::noc {

namespace {

using Payload = Fields<512>;

Flit finish(Header header, const Payload& bits) {
  Flit result{header, bits.extract<64>(0)};
  stamp(result);
  return result;
}

Flit tail(Header header, const Block& bytes) {
  if (header.form != Form::head) {
    throw std::invalid_argument("coherence packet has no data tail");
  }
  header.form = Form::tail;
  header.sequence = 1;
  Flit result{header, bytes};
  stamp(result);
  return result;
}

Payload fields(const Flit& flit) {
  Payload bits;
  bits.insert(0, flit.payload);
  return bits;
}

} // namespace

Formatter::Formatter(const Geometry& geometry, uint32_t node)
    : geometry_(geometry)
    , local_(geometry.point(node)) {}

Coordinate Formatter::point(uint8_t node) const {
  if (node >= 32) {
    throw std::out_of_range("coherence node exceeds five bits");
  }
  return geometry_.point(node % geometry_.size());
}

Header Formatter::header(const Request& request, Placement placement) const {
  Header result;
  result.form = carries_data(request.op) ? Form::head : Form::single;
  result.network = Network::request;
  result.quality = request.quality;
  result.die = placement.die;
  result.source = point(request.source);
  result.destination = point(home(request.address, placement.dual_die));
  result.id = request.id;
  result.operation = static_cast<uint8_t>(request.op);
  result.poison = request.poison;
  return result;
}

Header Formatter::header(const Response& response, Placement placement) const {
  Header result;
  result.form = carries_data(response.op) ? Form::head : Form::single;
  result.network = carries_data(response.op) ? Network::data : Network::response;
  result.quality = Quality::critical;
  result.die = placement.die;
  result.source = point(response.source);
  result.destination = point(response.destination);
  result.id = response.id;
  result.operation = static_cast<uint8_t>(response.op);
  result.poison = response.poison || response.uncorrectable;
  return result;
}

Flit Formatter::first(const Request& request, Placement placement) const {
  Payload bits;
  bits.put(0, 48, request.address);
  bits.put(48, 5, request.source);
  bits.put(53, 1, request.die);
  bits.put(54, 5, static_cast<unsigned>(request.op));
  bits.put(59, 4, request.atomic);
  bits.put(63, 3, request.type);
  bits.put(66, 2, request.sectors);
  bits.put(68, 3, request.partition);
  bits.put(71, 2, static_cast<unsigned>(request.quality));
  bits.put(73, 1, request.poison);
  bits.put(74, 8, request.id);
  bits.put(82, 64, request.compare);
  bits.put(146, 1, carries_data(request.op));
  return finish(header(request, placement), bits);
}

Flit Formatter::last(const Request& request, Placement placement) const {
  return tail(header(request, placement), request.data);
}

Flit Formatter::first(const Snoop& snoop, Placement placement) const {
  Header hdr;
  hdr.form = Form::single;
  hdr.network = Network::snoop;
  hdr.quality = Quality::high;
  hdr.multicast = (snoop.receivers & (snoop.receivers - 1)) != 0;
  hdr.route = hdr.multicast ? Route::multicast : Route::xy;
  hdr.die = placement.die;
  hdr.source = local_;
  hdr.destination = point(snoop.target);
  hdr.id = snoop.id;
  hdr.receivers = snoop.receivers;
  hdr.operation = static_cast<uint8_t>(snoop.op);
  Payload bits;
  bits.put(0, 48, snoop.address);
  bits.put(48, 5, snoop.target);
  bits.put(53, 16, snoop.receivers);
  bits.put(69, 4, static_cast<unsigned>(snoop.op));
  bits.put(73, 1, snoop.data);
  bits.put(74, 8, snoop.id);
  bits.put(82, 5, geometry_.index(local_));
  return finish(hdr, bits);
}

Flit Formatter::first(const Response& response, Placement placement) const {
  Payload bits;
  bits.put(0, 48, response.address);
  bits.put(48, 5, response.source);
  bits.put(53, 5, response.destination);
  bits.put(58, 4, static_cast<unsigned>(response.op));
  bits.put(62, 3, response.grant);
  bits.put(65, 2, response.sectors);
  bits.put(67, 1, response.dirty);
  bits.put(68, 1, response.corrected);
  bits.put(69, 1, response.uncorrectable);
  bits.put(70, 1, response.poison);
  bits.put(71, 8, response.id);
  return finish(header(response, placement), bits);
}

Flit Formatter::last(const Response& response, Placement placement) const {
  return tail(header(response, placement), response.data);
}

Request request_from(const Flit& head) {
  auto bits = fields(head);
  Request result;
  result.address = bits.get(0, 48);
  result.source = bits.get(48, 5);
  result.die = bits.get(53, 1);
  result.op = static_cast<Operation>(bits.get(54, 5));
  result.atomic = bits.get(59, 4);
  result.type = bits.get(63, 3);
  result.sectors = bits.get(66, 2);
  result.partition = bits.get(68, 3);
  result.quality = static_cast<Quality>(bits.get(71, 2));
  result.poison = bits.get(73, 1) || head.header.poison;
  result.id = bits.get(74, 8);
  result.compare = bits.get(82, 64);
  return result;
}

Snoop snoop_from(const Flit& head) {
  auto bits = fields(head);
  Snoop result;
  result.address = bits.get(0, 48);
  result.target = bits.get(48, 5);
  result.receivers = bits.get(53, 16);
  result.op = static_cast<Probe>(bits.get(69, 4));
  result.data = bits.get(73, 1);
  result.id = bits.get(74, 8);
  return result;
}

Response response_from(const Flit& head) {
  auto bits = fields(head);
  Response result;
  result.address = bits.get(0, 48);
  result.source = bits.get(48, 5);
  result.destination = bits.get(53, 5);
  result.op = static_cast<Reply>(bits.get(58, 4));
  result.grant = bits.get(62, 3);
  result.sectors = bits.get(65, 2);
  result.dirty = bits.get(67, 1);
  result.corrected = bits.get(68, 1);
  result.uncorrectable = bits.get(69, 1) || head.header.poison;
  result.poison = bits.get(70, 1) || head.header.poison;
  result.id = bits.get(71, 8);
  return result;
}

} // namespace vortex::b2::noc

// SPDX-License-Identifier: Apache-2.0
#include "flit.h"

namespace vortex::b2::noc {

Geometry::Geometry(uint32_t x, uint32_t y, uint32_t depth)
    : x_(x)
    , y_(y)
    , depth_(depth) {
  if (!x || x > 4 || !y || y > 4 || depth < 2 || depth > 16) {
    throw std::invalid_argument("unsupported NoC geometry");
  }
}

Coordinate Geometry::point(uint32_t node) const {
  if (node >= size()) {
    throw std::out_of_range("invalid NoC node");
  }
  return {static_cast<uint8_t>(node % x_), static_cast<uint8_t>(node / x_)};
}

uint32_t Geometry::index(Coordinate point) const {
  if (point.x >= x_ || point.y >= y_) {
    throw std::out_of_range("invalid NoC coordinate");
  }
  return point.y * x_ + point.x;
}

uint64_t Policy::pack() const {
  Fields<37> bits;
  bits.put(0, 1, strict);
  bits.put(1, 12, starvation);
  bits.put(13, 8, boost);
  for (size_t i = 0; i < weight.size(); ++i) {
    bits.put(21 + 4 * i, 4, weight[i]);
  }
  return bits.get(0, 37);
}

uint64_t Header::body() const {
  Fields<61> bits;
  bits.put(0, 1, poison);
  bits.put(1, 5, operation);
  bits.put(6, 16, receivers);
  bits.put(22, 1, multicast);
  bits.put(23, 4, sequence);
  bits.put(27, 8, id);
  bits.put(35, 4, destination.y);
  bits.put(39, 4, destination.x);
  bits.put(43, 4, source.y);
  bits.put(47, 4, source.x);
  bits.put(51, 1, die);
  bits.put(52, 2, static_cast<unsigned>(route));
  bits.put(54, 2, static_cast<unsigned>(quality));
  bits.put(56, 3, static_cast<unsigned>(network));
  bits.put(59, 2, static_cast<unsigned>(form));
  return bits.get(0, 61);
}

Header Header::unpack(uint64_t body, uint8_t parity) {
  Fields<61> bits;
  bits.put(0, 61, body);
  Header result;
  result.poison = bits.get(0, 1);
  result.operation = bits.get(1, 5);
  result.receivers = bits.get(6, 16);
  result.multicast = bits.get(22, 1);
  result.sequence = bits.get(23, 4);
  result.id = bits.get(27, 8);
  result.destination.y = bits.get(35, 4);
  result.destination.x = bits.get(39, 4);
  result.source.y = bits.get(43, 4);
  result.source.x = bits.get(47, 4);
  result.die = bits.get(51, 1);
  result.route = static_cast<Route>(bits.get(52, 2));
  result.quality = static_cast<Quality>(bits.get(54, 2));
  result.network = static_cast<Network>(bits.get(56, 3));
  result.form = static_cast<Form>(bits.get(59, 2));
  result.parity = parity;
  return result;
}

Frame pack(const Link& link) {
  Frame bits;
  if (link) {
    bits.put(0, 8, link->parity);
    bits.insert(8, link->payload);
    bits.put(520, 8, link->header.parity);
    bits.put(528, 61, link->header.body());
    bits.put(589, 1, 1);
  }
  return bits;
}

Link unpack(const Frame& frame) {
  if (!frame.get(589, 1)) {
    return {};
  }
  Flit result;
  result.parity = frame.get(0, 8);
  result.payload = frame.extract<64>(8);
  result.header = Header::unpack(frame.get(528, 61), frame.get(520, 8));
  return result;
}

} // namespace vortex::b2::noc

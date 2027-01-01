// SPDX-License-Identifier: Apache-2.0
#include "coherence.h"

namespace vortex::b2::noc {

bool Ready::any(const Messages& offered) const {
  return (request && offered.request) || (snoop && offered.snoop)
      || (response && offered.response);
}

bool carries_data(Operation op) {
  return op >= Operation::put_shared && op <= Operation::tensor_reduction;
}

bool carries_data(Reply op) {
  return (op >= Reply::shared && op <= Reply::modified)
      || op == Reply::hit_modified || op == Reply::hit_owned;
}

uint32_t home(uint64_t address, bool dual_die) {
  if (address >> 48) {
    throw std::out_of_range("coherence address exceeds 48 bits");
  }
  uint64_t granule = address >> (dual_die ? 9 : 8);
  return (granule ^ (granule >> 4) ^ (granule >> 9)) & 7;
}

RequestBits pack(const std::optional<Request>& packet) {
  RequestBits bits;
  if (packet) {
    const auto& req = *packet;
    bits.put(658, 1, 1);
    bits.put(650, 8, req.id);
    bits.put(645, 5, req.source);
    bits.put(644, 1, req.die);
    bits.put(639, 5, static_cast<unsigned>(req.op));
    bits.put(635, 4, req.atomic);
    bits.put(632, 3, req.type);
    bits.put(584, 48, req.address);
    bits.put(582, 2, req.sectors);
    bits.insert(70, req.data);
    bits.put(6, 64, req.compare);
    bits.put(3, 3, req.partition);
    bits.put(1, 2, static_cast<unsigned>(req.quality));
    bits.put(0, 1, req.poison);
  }
  return bits;
}

std::optional<Request> unpack(const RequestBits& bits) {
  if (!bits.get(658, 1)) {
    return {};
  }
  Request req;
  req.id = bits.get(650, 8);
  req.source = bits.get(645, 5);
  req.die = bits.get(644, 1);
  req.op = static_cast<Operation>(bits.get(639, 5));
  req.atomic = bits.get(635, 4);
  req.type = bits.get(632, 3);
  req.address = bits.get(584, 48);
  req.sectors = bits.get(582, 2);
  req.data = bits.extract<64>(70);
  req.compare = bits.get(6, 64);
  req.partition = bits.get(3, 3);
  req.quality = static_cast<Quality>(bits.get(1, 2));
  req.poison = bits.get(0, 1);
  return req;
}

SnoopBits pack(const std::optional<Snoop>& packet) {
  SnoopBits bits;
  if (packet) {
    bits.put(82, 1, 1);
    bits.put(74, 8, packet->id);
    bits.put(69, 5, packet->target);
    bits.put(53, 16, packet->receivers);
    bits.put(49, 4, static_cast<unsigned>(packet->op));
    bits.put(1, 48, packet->address);
    bits.put(0, 1, packet->data);
  }
  return bits;
}

std::optional<Snoop> unpack(const SnoopBits& bits) {
  if (!bits.get(82, 1)) {
    return {};
  }
  Snoop packet;
  packet.id = bits.get(74, 8);
  packet.target = bits.get(69, 5);
  packet.receivers = bits.get(53, 16);
  packet.op = static_cast<Probe>(bits.get(49, 4));
  packet.address = bits.get(1, 48);
  packet.data = bits.get(0, 1);
  return packet;
}

ResponseBits pack(const std::optional<Response>& packet) {
  ResponseBits bits;
  if (packet) {
    const auto& reply = *packet;
    bits.put(591, 1, 1);
    bits.put(583, 8, reply.id);
    bits.put(578, 5, reply.source);
    bits.put(573, 5, reply.destination);
    bits.put(569, 4, static_cast<unsigned>(reply.op));
    bits.put(566, 3, reply.grant);
    bits.put(518, 48, reply.address);
    bits.insert(6, reply.data);
    bits.put(4, 2, reply.sectors);
    bits.put(3, 1, reply.dirty);
    bits.put(2, 1, reply.corrected);
    bits.put(1, 1, reply.uncorrectable);
    bits.put(0, 1, reply.poison);
  }
  return bits;
}

std::optional<Response> unpack(const ResponseBits& bits) {
  if (!bits.get(591, 1)) {
    return {};
  }
  Response reply;
  reply.id = bits.get(583, 8);
  reply.source = bits.get(578, 5);
  reply.destination = bits.get(573, 5);
  reply.op = static_cast<Reply>(bits.get(569, 4));
  reply.grant = bits.get(566, 3);
  reply.address = bits.get(518, 48);
  reply.data = bits.extract<64>(6);
  reply.sectors = bits.get(4, 2);
  reply.dirty = bits.get(3, 1);
  reply.corrected = bits.get(2, 1);
  reply.uncorrectable = bits.get(1, 1);
  reply.poison = bits.get(0, 1);
  return reply;
}

} // namespace vortex::b2::noc

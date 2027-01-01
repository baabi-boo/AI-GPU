// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "collective/extension.h"
#include "monitor/check.h"

namespace collective_check {

using namespace monitor_check;
using router_check::verify;

inline uint8_t point(Coordinate p) {
  return (p.x << 4) | p.y;
}

inline Flit packet(check::Random& random) {
  auto flit = wires::flit(random);
  auto& h = flit.header;
  h.form = Form::single;
  h.network = Network::request;
  if (random.next() % 4) {
    h.operation = static_cast<uint8_t>(Operation::tensor_reduction);
  }
  if (random.next() % 8) {
    h.poison = false;
    h.source = geometry.point(random.next() % sites);
  }
  flit = encode(flit).flit;
  if (!(random.next() % 7)) {
    flit.parity ^= coin(random) ? 1 : 3;
  }
  return flit;
}

inline TreeCommand command(check::Random& random) {
  TreeCommand spec;
  spec.group = random.next() % 8;
  spec.op = static_cast<Collective>(random.next() % 4);
  spec.reduction = static_cast<Reduction>(random.next() % 4);
  spec.type = static_cast<LaneType>(random.next() % 5);
  spec.parent = geometry.point(random.next() % sites);
  spec.slice = random.next() % 16;
  spec.root = coin(random);
  spec.depth = random.next() % 8;
  spec.timeout = random.next() % 17;
  spec.children = random.next() % 5 ? random.next() % 16 : 0;
  spec.members = random.next() % 3 ? random.next() : 0;
  return spec;
}

void order();
void tree();

} // namespace collective_check

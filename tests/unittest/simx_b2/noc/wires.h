// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "noc/device.h"
#include "check.h"

namespace wires {

using namespace vortex::b2::noc;

class Session {
public:
  Session() {
    REQUIRE(vortex::SimPlatform::instance().initialize());
  }

  ~Session() {
    vortex::SimPlatform::instance().finalize();
  }
};

template <typename Words, size_t N>
void drive(Words& pin, const Fields<N>& bits) {
  for (size_t i = 0; i < bits.words().size(); ++i) {
    pin[i] = bits.words()[i];
  }
}

template <typename Words, size_t N>
void compare(const Words& pin, const Fields<N>& expected) {
  constexpr auto valid = N - 1;
  bool active = (pin[valid / 32] >> (valid % 32)) & 1;
  REQUIRE(active == bool(expected.get(valid, 1)));
  if (active) {
    for (size_t i = 0; i < expected.words().size(); ++i) {
      if (pin[i] != expected.words()[i]) {
        std::cerr << "word " << i << " expected 0x" << std::hex << expected.words()[i]
                  << " saw 0x" << pin[i] << std::dec << "\n";
      }
      REQUIRE(pin[i] == expected.words()[i]);
    }
  }
}

inline uint64_t number(check::Random& rng) {
  uint64_t high = rng.next();
  return high << 32 | rng.next();
}

inline bool coin(check::Random& rng) {
  return (rng.next() & 1) != 0;
}

inline Ready ready(check::Random& rng) {
  return {coin(rng), coin(rng), coin(rng)};
}

inline Request request(check::Random& rng) {
  Request packet;
  packet.id = rng.next();
  packet.source = rng.next() & 31;
  packet.die = coin(rng);
  packet.op = static_cast<Operation>(1 + rng.next() % 11);
  packet.atomic = rng.next() & 15;
  packet.type = rng.next() & 7;
  packet.address = number(rng) >> 16;
  packet.sectors = rng.next() & 3;
  packet.data = rng.bytes<Block>();
  packet.compare = number(rng);
  packet.partition = rng.next() & 7;
  packet.quality = static_cast<Quality>(rng.next() & 3);
  packet.poison = coin(rng);
  return packet;
}

inline Snoop snoop(check::Random& rng) {
  Snoop packet;
  packet.id = rng.next();
  packet.target = rng.next() & 31;
  packet.receivers = coin(rng) ? rng.next() : (1u << (rng.next() % 16));
  packet.op = static_cast<Probe>(1 + rng.next() % 5);
  packet.address = number(rng) >> 16;
  packet.data = coin(rng);
  return packet;
}

inline Response response(check::Random& rng) {
  Response packet;
  packet.id = rng.next();
  packet.source = rng.next() & 31;
  packet.destination = rng.next() & 31;
  packet.op = static_cast<Reply>(1 + rng.next() % 12);
  packet.grant = rng.next() & 7;
  packet.address = number(rng) >> 16;
  packet.data = rng.bytes<Block>();
  packet.sectors = rng.next() & 3;
  packet.dirty = coin(rng);
  packet.corrected = coin(rng);
  packet.uncorrectable = coin(rng);
  packet.poison = coin(rng);
  return packet;
}

inline Flit flit(check::Random& rng) {
  Flit value;
  auto body = number(rng) >> 3;
  value.header = Header::unpack(body, rng.next());
  value.payload = rng.bytes<Block>();
  value.parity = rng.next();
  return value;
}

inline void offer(Messages& input, check::Random& rng) {
  if (!input.request && coin(rng)) {
    input.request = request(rng);
  }
  if (!input.snoop && coin(rng)) {
    input.snoop = snoop(rng);
  }
  if (!input.response && coin(rng)) {
    input.response = response(rng);
  }
}

inline void consume(Messages& input, Ready accepted) {
  if (accepted.request) {
    input.request.reset();
  }
  if (accepted.snoop) {
    input.snoop.reset();
  }
  if (accepted.response) {
    input.response.reset();
  }
}

void protection();
void bridge();

} // namespace wires

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/checkpoint.h>
#include <aigpu/drm_journal.hpp>
#include "fixture.hpp"

#include <sstream>

namespace test {

/// The selected backing ranges include two fixed-domain objects,
/// three resident pages, an uncommitted hole, one saved random page,
/// one saved zero page and an unaligned logical end.
struct Snapshot {
  MockDevice board = device();
  File file = board.open(42);
  Lease lease = file.reserve(request());
  PageCache cache{lease};
  Region scratch = lease.allocate(41, Domain::system);
  Region local = lease.allocate(page + 9, Domain::local);
  Region memory = lease.allocate(5 * page + 77, Domain::managed);
  Region alias = memory.map(Mode::read_write, {10 * page, 35 * page, page, 0, 0, true});
  Region input = memory.map(Mode::read);
  Region weights = local.map(Mode::read);
  Bytes lhs = data(local.size(), 42);
  Bytes rhs = Bytes(memory.size(), 0);

  Snapshot() {
    write(local, lhs);
    local.seal();
    fill(scratch, 0x75);
    memory.slice(0, 4 * page).prefetch(Domain::local);
    memory.slice(5 * page, 77).prefetch(Domain::system);
    auto first = data(page);
    std::copy(first.begin(), first.end(), rhs.begin());
    std::fill_n(rhs.begin() + 2 * page, page, 0x8a);
    std::fill_n(rhs.begin() + 5 * page, 77, 0x15);
    write(memory.slice(0, page), first);
    fill(memory.slice(2 * page, page), 0x8a);
    fill(memory.slice(5 * page, 77), 0x15);
    cache.evict(memory.slice(0, 2 * page));
    cache.advise(memory.slice(0, 3 * page), {5, Domain::local, true});
    cache.advise(memory.slice(4 * page, page), {4, Domain::system, false});
  }

  std::vector<Binding> bindings() const {
    return {{"output", alias}, {"M", memory}, {"A", input.slice(page - 3, 2 * page + 91)},
            {"bias", scratch}, {"input", input}, {"hidden-0", alias.slice(1, 6)},
            {"weights.W", weights}, {"W", local}};
  }

  Checkpoint capture() const {
    return Checkpoint::capture(lease, bindings());
  }
};

inline Checkpoint decoded(const Bytes& input, ImageLimits limits = {}) {
  return Checkpoint::decode(input.data(), input.size(), limits);
}

inline Delta changes(const Bytes& input, ImageLimits limits = {}) {
  return Delta::decode(input.data(), input.size(), limits);
}

/// Independent bitwise CRC, used to reach format checks after editing
/// archives without depending on the runtime checksum implementation.
inline std::uint32_t crc(const Bytes& bytes) {
  std::uint32_t state = UINT32_MAX;
  for (std::size_t i = 0; i + 4 < bytes.size(); ++i) {
    state ^= bytes[i];
    for (int j = 0; j < 8; ++j) {
      state = (state >> 1) ^ ((state & 1) ? 0xedb88320U : 0);
    }
  }
  return ~state;
}

inline void put(Bytes& bytes, std::size_t offset, std::uint64_t value, std::size_t count = 4) {
  for (std::size_t i = 0; i < count; ++i) {
    bytes.at(offset + i) = static_cast<std::uint8_t>(value >> (8 * i));
  }
}

inline Bytes resign(Bytes bytes) {
  put(bytes, 12, bytes.size());
  put(bytes, bytes.size() - 4, crc(bytes));
  return bytes;
}

} // namespace test

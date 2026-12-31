// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

#include <zlib.h>

namespace aigpu::ccl::transport::internal {
namespace {

constexpr std::uint32_t magic = 0x4c434741; // AGCL
constexpr std::uint16_t version = 1;
constexpr unsigned checksum_offset = 44;

} // namespace

std::uint32_t checksum(Input payload) {
  static_assert(sizeof(uInt) >= 4);
  require(payload.bytes <= UINT32_MAX, Code::resource_limit, "collective frame length overflow");
  detail::end_address(payload.data, payload.bytes);
  const auto* bytes = static_cast<const Bytef*>(payload.data);
  return static_cast<std::uint32_t>(::crc32(0, bytes, static_cast<uInt>(payload.bytes)));
}

Header encode(const Identity& identity, Payload body) {
  Header header{};
  auto* p = header.data();
  store(p, magic, 4);
  store(p + 4, version, 2);
  p[6] = static_cast<std::uint8_t>(identity.message);
  p[7] = static_cast<std::uint8_t>(identity.operation);
  store(p + 8, identity.epoch, 8);
  store(p + 16, identity.sequence, 8);
  store(p + 24, identity.tag, 8);
  store(p + 32, identity.ranks, 4);
  store(p + 36, identity.source, 4);
  store(p + 40, identity.destination, 4);
  store(p + 48, identity.event, 8);
  store(p + 56, body.bytes, 4);
  store(p + 60, body.checksum, 4);
  store(p + checksum_offset, checksum({p, header.size()}), 4);
  return header;
}

Payload decode(Header header, const Identity& expected) {
  auto* p = header.data();
  auto check = load(p + checksum_offset, 4);
  store(p + checksum_offset, 0, 4);
  require(check == checksum({p, header.size()}), Code::corrupt_message,
          "collective header checksum mismatch");
  require(load(p, 4) == magic && load(p + 4, 2) == version, Code::unsupported,
          "unsupported collective transport framing");
  require(load(p + 8, 8) == expected.epoch && load(p + 16, 8) == expected.sequence
          && load(p + 24, 8) == expected.tag, Code::invalid_order,
          "collective epoch, sequence or tag mismatch");
  require(load(p + 32, 4) == expected.ranks && load(p + 36, 4) == expected.source
          && load(p + 40, 4) == expected.destination, Code::invalid_rank,
          "incorrect collective peer mapping");
  require(p[6] == static_cast<std::uint8_t>(expected.message)
          && p[7] == static_cast<std::uint8_t>(expected.operation)
          && load(p + 48, 8) == expected.event, Code::invalid_order,
          "unexpected collective operation, message or event");
  return {static_cast<std::uint32_t>(load(p + 56, 4)),
          static_cast<std::uint32_t>(load(p + 60, 4))};
}

} // namespace aigpu::ccl::transport::internal

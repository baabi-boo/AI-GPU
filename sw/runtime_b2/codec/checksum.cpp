// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::codec::impl {
namespace {

template <std::uint32_t Polynomial>
std::uint32_t reflected_crc(Input data) {
  static constexpr auto table = [] {
    std::array<std::uint32_t, 256> values{};
    for (std::uint32_t i = 0; i < values.size(); ++i) {
      std::uint32_t entry = i;
      for (unsigned bit = 0; bit < 8; ++bit) {
        entry = (entry >> 1) ^ ((entry & 1) ? Polynomial : 0);
      }
      values[i] = entry;
    }
    return values;
  }();
  std::uint32_t value = UINT32_MAX;
  for (std::size_t i = 0; i < data.bytes; ++i) {
    value = (value >> 8) ^ table[(value ^ data.data[i]) & 255];
  }
  return ~value;
}

std::uint32_t rotate(std::uint32_t value, unsigned amount) {
  return (value << amount) | (value >> (32 - amount));
}

// Constants from the XXH32 frame checksum specification.
constexpr std::uint32_t prime1 = 0x9e3779b1;
constexpr std::uint32_t prime2 = 0x85ebca77;
constexpr std::uint32_t prime3 = 0xc2b2ae3d;
constexpr std::uint32_t prime4 = 0x27d4eb2f;
constexpr std::uint32_t prime5 = 0x165667b1;

std::uint32_t stripes(Input& bytes) {
  std::array<std::uint32_t, 4> sums{prime1 + prime2, prime2, 0, 0u - prime1};
  do {
    for (auto& sum : sums) {
      sum = rotate(sum + bytes.little(4) * prime2, 13) * prime1;
    }
  } while (bytes.bytes >= 16);
  return rotate(sums[0], 1) + rotate(sums[1], 7) + rotate(sums[2], 12) + rotate(sums[3], 18);
}

} // namespace

std::uint32_t crc32(Input data) {
  return reflected_crc<0xedb88320>(data);
}

std::uint32_t masked_crc32c(Input data) {
  return rotate(reflected_crc<0x82f63b78>(data), 17) + 0xa282ead8;
}

std::uint32_t adler32(Input data) {
  constexpr std::uint32_t modulus = 65521;
  std::uint32_t a = 1;
  std::uint32_t b = 0;
  while (!data.empty()) {
    // At most 5552 terms accumulate between reductions so even all-FF
    // input starting at the largest residues fits a 32-bit accumulator.
    const auto part = data.take(std::min<std::size_t>(data.bytes, 5552));
    for (std::size_t i = 0; i < part.bytes; ++i) {
      a += part.data[i];
      b += a;
    }
    a %= modulus;
    b %= modulus;
  }
  return (b << 16) | a;
}

std::uint32_t xxh32(Input data) {
  const auto length = static_cast<std::uint32_t>(data.bytes);
  auto hash = length >= 16 ? stripes(data) : prime5;
  hash += length;
  while (data.bytes >= 4) {
    hash = rotate(hash + data.little(4) * prime3, 17) * prime4;
  }
  while (!data.empty()) {
    hash = rotate(hash + data.pop() * prime5, 11) * prime1;
  }
  hash = (hash ^ (hash >> 15)) * prime2;
  hash = (hash ^ (hash >> 13)) * prime3;
  return hash ^ (hash >> 16);
}

} // namespace aigpu::b2::codec::impl

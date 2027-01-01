// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <stdexcept>

namespace vortex::b2::noc {

/// Fixed-width bit string with a little-endian word representation.
/// Preserve zeroes above the declared width even when decoding a
/// partial final word from a capture.
template <size_t Width>
class Fields {
  static_assert(Width > 0);

public:
  static constexpr size_t bits = Width;
  using Words = std::array<uint32_t, (Width + 31) / 32>;

  Fields() = default;

  explicit Fields(const Words& words)
      : words_(words) {
    if constexpr (Width % 32) {
      if (words_.back() >> (Width % 32)) {
        throw std::invalid_argument("nonzero padding above NoC record");
      }
    }
  }

  const Words& words() const {
    return words_;
  }

  uint64_t get(size_t first, unsigned count) const {
    check(first, count);
    uint64_t value = 0;
    for (unsigned done = 0; done < count;) {
      auto index = first + done;
      unsigned shift = index % 32;
      unsigned room = 32 - shift;
      unsigned length = count - done < room ? count - done : room;
      uint32_t part = (words_[index / 32] >> shift) & mask(length);
      value |= uint64_t{part} << done;
      done += length;
    }
    return value;
  }

  void put(size_t first, unsigned count, uint64_t value) {
    check(first, count);
    if (count < 64 && value >> count) {
      throw std::out_of_range("value exceeds NoC field");
    }
    for (unsigned done = 0; done < count;) {
      auto index = first + done;
      unsigned shift = index % 32;
      unsigned room = 32 - shift;
      unsigned length = count - done < room ? count - done : room;
      uint32_t part = static_cast<uint32_t>(value >> done) & mask(length);
      auto& target = words_[index / 32];
      target = (target & ~(mask(length) << shift)) | (part << shift);
      done += length;
    }
  }

  template <size_t Size>
  void insert(size_t first, const std::array<uint8_t, Size>& bytes) {
    if (first > Width || Size > (Width - first) / 8) {
      throw std::out_of_range("NoC data insertion exceeds record");
    }
    for (size_t i = 0; i < Size; ++i) {
      put(first + 8 * i, 8, bytes[i]);
    }
  }

  template <size_t Size>
  std::array<uint8_t, Size> extract(size_t first) const {
    if (first > Width || Size > (Width - first) / 8) {
      throw std::out_of_range("NoC data extraction exceeds record");
    }
    std::array<uint8_t, Size> bytes;
    for (size_t i = 0; i < Size; ++i) {
      bytes[i] = get(first + 8 * i, 8);
    }
    return bytes;
  }

private:
  static constexpr uint32_t mask(unsigned length) {
    return UINT32_MAX >> (32 - length);
  }

  static void check(size_t first, unsigned count) {
    if (first >= Width || !count || count > 64 || count > Width - first) {
      throw std::out_of_range("NoC field exceeds record");
    }
  }

  Words words_{};
};

} // namespace vortex::b2::noc

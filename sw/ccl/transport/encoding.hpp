// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "session.hpp"

#include <cstring>

namespace aigpu::ccl::transport::internal {

inline Input view(const Bytes& bytes) {
  return {bytes.data(), bytes.size()};
}

inline void store(std::uint8_t* data, std::uint64_t value, unsigned bytes) {
  for (unsigned i = 0; i < bytes; ++i) {
    data[i] = static_cast<std::uint8_t>(value >> (i * 8));
  }
}

inline std::uint64_t load(const std::uint8_t* data, unsigned bytes) {
  std::uint64_t value = 0;
  for (unsigned i = 0; i < bytes; ++i) {
    value |= std::uint64_t(data[i]) << (i * 8);
  }
  return value;
}

/// All control records have an explicit little-endian layout independent
/// of pointer widths, C++ object layout or host padding bytes.
class Encoder final {
public:
  explicit Encoder(std::size_t limit)
      : limit_(limit) {}

  void u32(std::uint32_t value) {
    store(append(4), value, 4);
  }

  void u64(std::uint64_t value) {
    store(append(8), value, 8);
  }

  void extent(std::size_t value) {
    require(value <= UINT32_MAX, Code::resource_limit, "control record count too large");
    u32(static_cast<std::uint32_t>(value));
  }

  void shape(const Shape& values) {
    extent(values.size());
    for (auto value : values) {
      u64(value);
    }
  }

  void raw(Input input) {
    if (input.bytes) {
      detail::end_address(input.data, input.bytes);
      std::memcpy(append(input.bytes), input.data, input.bytes);
    }
  }

  Bytes finish() && {
    return std::move(bytes_);
  }

private:
  std::uint8_t* append(std::size_t bytes) {
    const auto first = bytes_.size();
    require(bytes <= limit_ - first, Code::resource_limit, "control record exceeds byte budget");
    bytes_.resize(first + bytes);
    return bytes_.data() + first;
  }

  const std::size_t limit_;
  Bytes bytes_;
};

class Decoder final {
public:
  explicit Decoder(const Bytes& record)
      : bytes_(record) {}

  std::uint32_t u32() {
    return static_cast<std::uint32_t>(load(take(4), 4));
  }

  std::uint64_t u64() {
    return load(take(8), 8);
  }

  std::size_t extent() {
    const auto value = u64();
    require(value <= PTRDIFF_MAX, Code::overflow, "control value is not addressable");
    return static_cast<std::size_t>(value);
  }

  Bytes bytes(std::size_t length) {
    if (!length) {
      return {};
    }
    const auto* begin = take(length);
    return {begin, begin + length};
  }

  void finish() const {
    require(cursor_ == bytes_.size(), Code::corrupt_message, "unexpected trailing control bytes");
  }

private:
  const std::uint8_t* take(std::size_t count) {
    require(count <= bytes_.size() - cursor_, Code::corrupt_message,
            "truncated collective control payload");
    auto* first = bytes_.data() + cursor_;
    cursor_ += count;
    return first;
  }

  const Bytes& bytes_;
  std::size_t cursor_ = 0;
};

} // namespace aigpu::ccl::transport::internal

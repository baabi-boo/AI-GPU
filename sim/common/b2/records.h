// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <charconv>
#include <cstdint>
#include <istream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace vortex::b2 {

/// Reader for line-oriented simulation inputs. Commands and comments
/// cannot allocate arbitrary lines or spill into the next record.
class Records {
public:
  explicit Records(std::istream& input)
      : input_(input) {}

  Records(const Records&) = delete;
  Records& operator=(const Records&) = delete;

  bool next();
  std::string_view field();
  void finish();
  std::vector<uint8_t> payload();
  std::vector<uint8_t> mask(size_t size);

  template <typename T>
  T number() {
    static_assert(std::is_unsigned_v<T>);
    auto text = field();
    int radix = 10;
    if (text.substr(0, 2) == "0x") {
      text.remove_prefix(2);
      radix = 16;
    }
    T result{};
    auto end = text.data() + text.size();
    auto status = std::from_chars(text.data(), end, result, radix);
    if (status.ec != std::errc{} || status.ptr != end) {
      fail("invalid unsigned integer");
    }
    return result;
  }

  template <class Bytes>
  Bytes bytes() {
    auto text = field();
    Bytes result;
    if (text.size() != result.size() * 2) {
      fail("incorrect payload length");
    }
    for (auto& byte : result) {
      const char* start = text.data();
      auto status = std::from_chars(start, start + 2, byte, 16);
      if (status.ec != std::errc{} || status.ptr != start + 2) {
        fail("invalid hex byte");
      }
      text.remove_prefix(2);
    }
    return result;
  }

  [[noreturn]] void fail(const std::string& reason) const;

private:
  void skip();

  std::istream& input_;
  uint64_t line_ = 0;
  std::array<char, 4097> buffer_{};
  std::string_view remaining_;
};

template <size_t Size>
std::string hex_bytes(const std::array<uint8_t, Size>& bytes) {
  const char alphabet[] = "0123456789abcdef";
  std::string text(bytes.size() * 2, '0');
  size_t index = 0;
  for (auto byte : bytes) {
    text[index++] = alphabet[byte >> 4];
    text[index++] = alphabet[byte & 15];
  }
  return text;
}

} // namespace vortex::b2

// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

namespace aigpu::b2::codec::impl {
namespace {

std::size_t extended_length(Input& input, std::size_t code, std::size_t base) {
  std::size_t length = base + code;
  if (code == 15) {
    for (;;) {
      const std::size_t extra = input.pop();
      size_check(length <= UINT32_MAX - extra);
      length += extra;
      if (extra != 255) {
        break;
      }
    }
  }
  return length;
}

std::size_t literal_count(Input& input, unsigned tag) {
  const auto code = tag >> 2;
  if (code < 60) {
    return code + 1;
  }
  const auto length_minus_one = input.little(code - 59);
  size_check(length_minus_one != UINT32_MAX);
  return length_minus_one + 1;
}

} // namespace

std::size_t lz4(Input input, Output output) {
  History history(output);
  std::optional<std::size_t> last_match;
  for (;;) {
    const auto token = input.pop();
    const auto literal_bytes = extended_length(input, token >> 4, 0);
    history.append(input.take(literal_bytes));
    if (input.empty()) {
      // The terminal sequence contains literals only. Short literal-only
      // blocks can be smaller than five bytes, including an empty block.
      if (last_match) {
        syntax(literal_bytes >= 5, "LZ4 needs at least five terminal literals");
        syntax(history.written() - *last_match >= 12, "LZ4 final match starts too late");
      }
      return history.written();
    }
    const auto distance = input.little(2);
    const auto length = extended_length(input, token & 15, 4);
    last_match = history.written();
    history.copy(distance, length);
  }
}

std::uint32_t snappy_length(Input& input) {
  std::uint32_t value = 0;
  for (unsigned shift = 0; shift <= 28; shift += 7) {
    const auto byte = input.pop();
    syntax(shift < 28 || byte < 16, "Snappy length exceeds 32 bits");
    value |= std::uint32_t(byte & 127) << shift;
    if (byte < 128) {
      return value;
    }
  }
  throw DecodeError(Fault::syntax, "unterminated Snappy length");
}

void snappy(Input input, Output output) {
  size_check(snappy_length(input) == output.bytes);
  History history(output);
  while (!input.empty()) {
    const auto tag = input.pop();
    switch (tag & 3) {
    case 0: {
      const auto count = literal_count(input, tag);
      history.append(input.take(count));
      break;
    }
    case 1: {
      const auto count = 4 + ((tag >> 2) & 7);
      const auto distance = ((std::uint32_t(tag) & 0xe0) << 3) | input.pop();
      history.copy(distance, count);
      break;
    }
    case 2:
    case 3: {
      const auto count = 1 + (tag >> 2);
      const auto distance = input.little((tag & 3) == 2 ? 2 : 4);
      history.copy(distance, count);
      break;
    }
    }
  }
  size_check(history.written() == output.bytes);
}

} // namespace aigpu::b2::codec::impl

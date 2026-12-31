// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/codec.hpp>

#include <algorithm>
#include <array>
#include <cstring>
#include <limits>
#include <mutex>

namespace aigpu::b2::codec::impl {

inline void check(bool condition, Fault fault, const char* message) {
  if (!condition) {
    throw DecodeError(fault, message);
  }
}

inline void syntax(bool condition, const char* message) {
  check(condition, Fault::syntax, message);
}

inline void size_check(bool condition) {
  check(condition, Fault::size, "decoded size or compressed extent mismatch");
}

struct Input {
  const std::uint8_t* data;
  std::size_t bytes;

  bool empty() const noexcept {
    return bytes == 0;
  }

  Input take(std::size_t length) {
    syntax(length <= bytes, "truncated compressed input");
    const Input result{data, length};
    if (length != 0) {
      data += length;
      bytes -= length;
    }
    return result;
  }

  std::uint8_t pop() {
    const auto token = take(1);
    return *token.data;
  }

  std::uint32_t little(std::size_t count) {
    const auto value = take(count);
    std::uint32_t result = 0;
    for (std::size_t i = 0; i < count; ++i) {
      result |= std::uint32_t(value.data[i]) << (8 * i);
    }
    return result;
  }

  std::uint32_t big(std::size_t count) {
    const auto value = take(count);
    std::uint32_t result = 0;
    for (std::size_t i = 0; i < count; ++i) {
      result = (result << 8) | value.data[i];
    }
    return result;
  }

  void expect(std::uint8_t byte) {
    syntax(pop() == byte, "invalid container magic or version");
  }
};

struct Output {
  std::uint8_t* data;
  std::size_t bytes;

  Output take(std::size_t length) {
    size_check(length <= bytes);
    const Output result{data, length};
    if (length != 0) {
      data += length;
      bytes -= length;
    }
    return result;
  }

  Input view() const noexcept {
    return {data, bytes};
  }
};

/// A null destination enables a bounded length-only pass over LZ4 tokens.
/// A match may deliberately read data just written by this same match.
class History final {
public:
  explicit History(Output target)
      : target_(target) {}

  std::size_t written() const noexcept {
    return written_;
  }

  void literal(std::uint8_t value) {
    size_check(written_ < target_.bytes);
    if (target_.data) {
      target_.data[written_] = value;
    }
    ++written_;
  }

  void append(Input block) {
    size_check(block.bytes <= target_.bytes - written_);
    if (target_.data && block.bytes) {
      std::memcpy(target_.data + written_, block.data, block.bytes);
    }
    written_ += block.bytes;
  }

  void copy(std::size_t distance, std::size_t length) {
    check(distance && distance <= written_ && distance <= 65536,
          Fault::distance, "invalid backreference or history overflow");
    size_check(length <= target_.bytes - written_);
    if (target_.data) {
      auto* end = target_.data + written_;
      const auto* start = end - distance;
      for (std::size_t i = 0; i < length; ++i) {
        end[i] = start[i];
      }
    }
    written_ += length;
  }

private:
  Output target_;
  std::size_t written_ = 0;
};

struct State {
  State(Options options, Cycle cycle);
  void validate(Request request, std::size_t input_bytes, std::size_t output_bytes) const;
  void run(Request request, Input input, Output output);

  const Options options;
  const Cycle cycle;
  std::recursive_mutex port_mutex;
  bool active = false;
  std::mutex stats_mutex;
  Stats stats;
};

/// One record, including all chunks of a framed stream.
class Record final {
public:
  explicit Record(State& state)
      : state_(state) {}

  void process(Request request, Input input, Output output);
  const Stats& stats() const noexcept {
    return stats_;
  }

private:
  void raw(Format format, Input input, Output output);
  void stored(Input input, Output output);
  void count_block();
  void gzip(Input input, Output output);
  void zlib(Input input, Output output);
  void lz4_frame(Input input, Output output);
  void snappy_stream(Input input, Output output);
  void port(Format format, Input input, Output output);

  State& state_;
  Stats stats_;
  std::size_t blocks_ = 0;
};

std::uint32_t crc32(Input data);
std::uint32_t masked_crc32c(Input data);
std::uint32_t adler32(Input data);
std::uint32_t xxh32(Input data);

std::size_t lz4(Input input, Output output);
std::uint32_t snappy_length(Input& input);
void snappy(Input input, Output output);
void deflate(Input input, Output output);

} // namespace aigpu::b2::codec::impl

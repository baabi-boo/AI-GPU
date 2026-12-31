// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace check {

inline uint64_t assertions = 0;
inline uint64_t cycle = 0;

inline void require(bool value, const char* expression, const char* file, int line) {
  if (!value) {
    throw std::runtime_error(std::string(file) + ":" + std::to_string(line)
                             + " at cycle " + std::to_string(cycle) + ": " + expression);
  }
  ++assertions;
}

#define REQUIRE(e) check::require(bool(e), #e, __FILE__, __LINE__)

template <class Exception = std::invalid_argument, class Invoke>
void rejects(Invoke invoke) {
  try {
    invoke();
  } catch (const Exception&) {
    ++assertions;
    return;
  }
  throw std::runtime_error("accepted invalid input");
}

template <class Top>
void edge(Top& dut) {
  dut.clk = 1;
  dut.eval();
  dut.clk = 0;
  dut.eval();
}

template <class Top>
void reset(Top& dut) {
  dut.clk = 0;
  dut.reset = 1;
  dut.eval();
  edge(dut);
  dut.reset = 0;
}

class Random {
public:
  explicit Random(uint64_t seed) : value_(seed) {}

  uint32_t next() {
    value_ ^= value_ << 13;
    value_ ^= value_ >> 7;
    value_ ^= value_ << 17;
    return static_cast<uint32_t>(value_);
  }

  template <class Bytes>
  Bytes bytes() {
    Bytes data;
    for (auto& value : data) {
      value = static_cast<uint8_t>(next());
    }
    return data;
  }

private:
  uint64_t value_;
};

template <typename Words, size_t N>
void write(Words& words, const std::array<uint8_t, N>& bytes) {
  static_assert(N % 4 == 0);
  for (size_t i = 0; i < N; i += 4) {
    words[i / 4] = uint32_t(bytes[i]) | (uint32_t(bytes[i + 1]) << 8)
                 | (uint32_t(bytes[i + 2]) << 16) | (uint32_t(bytes[i + 3]) << 24);
  }
}

template <class Bytes, typename Words>
Bytes read(const Words& words) {
  Bytes bytes;
  for (size_t i = 0; i < bytes.size(); ++i) {
    bytes[i] = static_cast<uint8_t>(words[i / 4] >> (8 * (i % 4)));
  }
  return bytes;
}

template <typename Test>
int run(const char* name, Test test) {
  try {
    test();
    std::cout << name << " passed " << assertions << " checks\n";
    return 0;
  } catch (const std::exception& error) {
    std::cerr << name << " failed: " << error.what() << "\n";
    return 1;
  }
}

} // namespace check

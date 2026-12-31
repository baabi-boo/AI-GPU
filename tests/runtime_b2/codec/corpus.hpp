// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/codec.hpp>
#include <fstream>
#include <iostream>
#include <sstream>

namespace suite {

using namespace aigpu::b2;
using namespace aigpu::b2::codec;
using Bytes = std::vector<std::uint8_t>;

inline void expect(bool ok, const std::string& description) {
  if (!ok) {
    throw std::runtime_error(description);
  }
}

template <typename Operation>
void fail(Code code, Operation operation) {
  try {
    operation();
  } catch (const Error& error) {
    expect(error.code() == code, error.what());
    return;
  }
  throw std::runtime_error(std::string("missing error ") + name(code));
}

template <typename Operation>
void fault(Fault reason, Operation operation) {
  try {
    operation();
  } catch (const DecodeError& error) {
    expect(error.reason() == reason, error.what());
    return;
  }
  throw std::runtime_error(std::string("missing decode error ") + name(reason));
}

inline unsigned digit(char value) {
  if (value >= '0' && value <= '9') {
    return value - '0';
  }
  if (value >= 'a' && value <= 'f') {
    return value - 'a' + 10;
  }
  throw std::runtime_error("invalid hex digit");
}

inline Bytes decode_hex(const std::string& text) {
  if (text == "-") {
    return {};
  }
  expect(!text.empty() && text.size() % 2 == 0, "invalid hexadecimal vector");
  Bytes result(text.size() / 2);
  for (std::size_t i = 0; i < result.size(); ++i) {
    result[i] = 16 * digit(text[i * 2]) + digit(text[i * 2 + 1]);
  }
  return result;
}

struct Case {
  std::string title;
  Request request;
  unsigned status;
  std::size_t bytes;
  Bytes expected;
  Bytes packed;
};

inline std::vector<Case> load(const char* filename, bool stock) {
  std::ifstream file(filename);
  expect(file.good(), "cannot open vector file");
  std::vector<Case> result;
  std::string line;
  while (std::getline(file, line)) {
    std::istringstream row(line);
    std::string title;
    std::string expected;
    std::string packed;
    unsigned codec;
    unsigned status;
    std::size_t bytes;
    expect(bool(row >> title >> codec >> status >> bytes >> expected >> packed), "truncated vector");
    std::string extra;
    expect(!(row >> extra), "extra vector fields");
    if (stock && codec == 3) {
      // Wire codec 3 is reserved, so no enum exposes it as a raw request.
      expect(status == 4 && title == "reserved_codec_drain", title);
      continue;
    }
    expect(codec <= (stock ? 2u : 6u) && status <= 5, title);
    result.push_back({title, {static_cast<Format>(codec)}, status, bytes,
                      decode_hex(expected), decode_hex(packed)});
  }
  expect(file.eof() && result.size() > 200, "incomplete vector file");
  return result;
}

inline unsigned response(Fault reason) {
  switch (reason) {
  case Fault::syntax:
    return 1;
  case Fault::size:
    return 2;
  case Fault::distance:
    return 3;
  case Fault::unsupported:
    return 4;
  case Fault::checksum:
    return 5;
  default:
    return 6;
  }
}

inline void verify(const Decoder& decoder, const std::vector<Case>& tests, bool stock) {
  const auto begin = decoder.stats();
  std::size_t valid = 0;
  std::size_t bytes = 0;
  std::size_t packed = 0;
  for (const auto& test : tests) {
    packed += test.packed.size();
    try {
      const auto output = decoder.decode(test.request, test.packed.data(), test.packed.size(),
                                         test.bytes);
      expect(test.status == 0, test.title + " accepted malformed data");
      expect(output == test.expected, test.title + " output mismatch");
      ++valid;
      bytes += output.size();
    } catch (const DecodeError& error) {
      const auto actual = response(error.reason());
      const bool exact = (stock && decoder.uses_port()) || test.status >= 4;
      const bool correct = actual <= 5 && test.status != 0
                           && (exact ? actual == test.status : actual <= 3);
      expect(correct, test.title + " expected " + std::to_string(test.status)
                      + " returned " + name(error.reason()) + " " + error.what());
    }
  }
  const auto end = decoder.stats();
  expect(valid && valid < tests.size(), "corpus needs successes and failures");
  expect(end.attempts - begin.attempts == tests.size(), "record count mismatch");
  expect(end.succeeded - begin.succeeded == valid, "success count mismatch");
  expect(end.failed - begin.failed == tests.size() - valid, "failure count mismatch");
  expect(end.input_bytes - begin.input_bytes == packed, "input bytes mismatch");
  expect(end.output_bytes - begin.output_bytes == bytes, "output bytes mismatch");
  if (stock && decoder.uses_port()) {
    expect(end.port_input_bytes - begin.port_input_bytes == packed, "port did not drain all input");
    expect(end.raw_blocks - begin.raw_blocks == tests.size(), "backend mismatch");
  }
  if (!stock) {
    expect(end.stored_blocks > begin.stored_blocks, "verbatim blocks not exercised");
    expect(end.checksum_errors > begin.checksum_errors, "checksum errors not exercised");
  }
  std::cout << (stock ? "raw" : "framed") << " records " << tests.size()
            << ", successes " << valid << ", decoded bytes " << bytes
            << ", port cycles " << end.port_cycles - begin.port_cycles << '\n';
}

} // namespace suite

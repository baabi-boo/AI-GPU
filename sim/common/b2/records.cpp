// SPDX-License-Identifier: Apache-2.0
#include "records.h"

namespace vortex::b2 {

namespace {

constexpr std::string_view separators = " \t\r";

} // namespace

void Records::skip() {
  auto first = remaining_.find_first_not_of(separators);
  if (first == std::string_view::npos) {
    remaining_ = {};
  } else {
    remaining_.remove_prefix(first);
  }
}

bool Records::next() {
  finish();
  while (true) {
    ++line_;
    if (!input_.getline(buffer_.data(), buffer_.size())) {
      if (input_.bad()) {
        fail("input stream error");
      }
      if (input_.eof() && !input_.gcount()) {
        return false;
      }
      fail("invalid input or record larger than 4096 bytes");
    }
    auto count = input_.gcount();
    // getline also counts the newline when present.
    auto length = static_cast<size_t>(input_.eof() ? count : count - 1);
    std::string_view text(buffer_.data(), length);
    if (text.find('\0') != std::string_view::npos) {
      fail("embedded null byte");
    }
    remaining_ = text.substr(0, text.find('#'));
    skip();
    if (!remaining_.empty()) {
      return true;
    }
  }
}

std::string_view Records::field() {
  skip();
  if (remaining_.empty()) {
    fail("missing argument");
  }
  auto token = remaining_.substr(0, remaining_.find_first_of(separators));
  remaining_.remove_prefix(token.size());
  return token;
}

std::vector<uint8_t> Records::payload() {
  auto text = field();
  if (text.size() % 2) {
    fail("partial write byte");
  }
  std::vector<uint8_t> data(text.size() / 2);
  for (auto& byte : data) {
    const char* first = text.data();
    auto result = std::from_chars(first, first + 2, byte, 16);
    if (result.ec != std::errc{} || result.ptr != first + 2) {
      fail("invalid write byte");
    }
    text.remove_prefix(2);
  }
  return data;
}

std::vector<uint8_t> Records::mask(size_t size) {
  auto text = field();
  if (text.size() != size) {
    fail("one enable digit required per write byte");
  }
  std::vector<uint8_t> mask;
  mask.reserve(size);
  for (auto digit : text) {
    if (digit != '0' && digit != '1') {
      fail("invalid enable digit");
    }
    mask.push_back(digit == '1');
  }
  return mask;
}

void Records::finish() {
  skip();
  if (!remaining_.empty()) {
    fail("unexpected trailing argument");
  }
}

void Records::fail(const std::string& reason) const {
  throw std::invalid_argument("line " + std::to_string(line_) + ": " + reason);
}

} // namespace vortex::b2

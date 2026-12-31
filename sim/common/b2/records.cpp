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

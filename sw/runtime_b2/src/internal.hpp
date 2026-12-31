// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu/runtime.hpp"
#include "memory.hpp"

#include <algorithm>
#include <limits>

namespace aigpu::b2::detail {

[[noreturn]] void fail(Code code, const char* reason);

inline void require(bool condition, Code code, const char* reason) {
  if (!condition) {
    fail(code, reason);
  }
}

inline std::size_t checked_add(std::size_t a, std::size_t b) {
  require(a <= std::numeric_limits<std::size_t>::max() - b,
          Code::out_of_range, "byte sum overflow");
  return a + b;
}

inline std::size_t checked_multiply(std::size_t a, std::size_t b) {
  require(b == 0 || a <= std::numeric_limits<std::size_t>::max() / b,
          Code::out_of_range, "byte product overflow");
  return a * b;
}

inline void check_range(std::size_t total, std::size_t offset, std::size_t length) {
  require(length > 0, Code::invalid_argument, "empty byte range");
  require(offset <= total && length <= total - offset,
          Code::out_of_range, "byte range exceeds allocation");
}

struct Access {
  static const std::shared_ptr<Allocation>& owner(const Buffer& buffer) noexcept {
    return buffer.owner_;
  }

  static Buffer buffer(std::shared_ptr<Allocation> owner) {
    const auto size = owner->size;
    return Buffer(std::move(owner), 0, size);
  }

  static const std::shared_ptr<const Definition>& definition(const Command& command) {
    require(command.definition_ != nullptr, Code::invalid_handle, "empty command");
    return command.definition_;
  }

  static Command command(Kind kind, std::string label, std::vector<Use> uses,
                         HostFunction function);

  static Ticket ticket(std::shared_ptr<Signal> signal) {
    return Ticket(std::move(signal));
  }

  static const std::shared_ptr<Signal>& signal(const Ticket& ticket) {
    require(ticket.valid(), Code::invalid_handle, "empty ticket");
    return ticket.signal_;
  }

  static Stream stream(std::shared_ptr<StreamState> state) {
    return Stream(std::move(state));
  }

  static const std::shared_ptr<StreamState>& state(const Stream& stream) {
    require(stream.state_ != nullptr, Code::invalid_handle, "empty stream");
    return stream.state_;
  }
};

inline std::uint8_t* data(const Buffer& buffer) noexcept {
  return Access::owner(buffer)->data() + buffer.offset();
}

inline bool conflicts(const Use& a, const Use& b) noexcept {
  return (a.mode != Mode::read || b.mode != Mode::read) && a.buffer.overlaps(b.buffer);
}

bool conflicts(const std::vector<Use>& left, const std::vector<Use>& right) noexcept;

class Transfer final {
public:
  explicit Transfer(const Use& use);
  void commit() noexcept;

  const Use& use;
  std::vector<std::uint8_t> bytes;
};

class Definition final {
public:
  Definition(Kind kind, std::string label, std::vector<Use> uses, HostFunction function);
  void execute() const;

  const Kind kind;
  const std::string label;
  const std::vector<Use> uses;
  const HostFunction function;
  std::size_t read_bytes = 0;
  std::size_t write_bytes = 0;
  std::size_t staging_bytes = 0;
};

struct Step {
  Command command;
  std::vector<std::size_t> predecessors;
};

/// Each predecessor index must be smaller than the step's own index.
std::vector<Ticket> submit_batch(const Stream& stream, const std::vector<Step>& steps,
                                 const std::vector<Ticket>& after);

} // namespace aigpu::b2::detail

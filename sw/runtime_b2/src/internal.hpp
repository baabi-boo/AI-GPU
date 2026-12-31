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

/// Built-in transforms may snapshot an overlapping input. Distinct outputs never alias.
enum class AliasPolicy : std::uint8_t { reject, snapshot_inputs };

/// Controls order for a resource whose physical ranges are unknown at admission.
struct Domain {
  explicit Domain(std::shared_ptr<Pool> pool)
      : pool(std::move(pool)) {}

  const std::shared_ptr<Pool> pool;
};

struct DomainUse {
  std::shared_ptr<const Domain> owner;
  bool write = false;

  bool conflicts(const DomainUse& other) const noexcept {
    return owner && owner == other.owner && (write || other.write);
  }
};

struct DynamicUse {
  std::size_t size;
  Mode mode;
  bool staged = true;

  bool operator==(const DynamicUse& other) const noexcept {
    return size == other.size && mode == other.mode && staged == other.staged;
  }
};

struct Access {
  /// Bind an unpublished context to a partition and reclaim its pool on shutdown.
  static std::shared_ptr<Pool> partition(Context& context, std::weak_ptr<Scheduler>& controller);
  static void halt(const std::weak_ptr<Scheduler>& controller, bool cancel);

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
                         HostFunction function, AliasPolicy policy = AliasPolicy::reject);

  static Command controlled(Kind kind, std::string label, std::vector<Use> uses,
                            HostFunction function, DomainUse domain,
                            std::vector<DynamicUse> dynamic = {});

  static Arguments arguments(std::vector<Transfer>& transfers) {
    return Arguments(transfers);
  }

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
  Transfer(Mode mode, std::size_t size);
  void commit(const Buffer& destination) noexcept;

  const Mode mode;
  std::vector<std::uint8_t> bytes;
};

class Definition final {
public:
  Definition(Kind kind, std::string label, std::vector<Use> uses,
             HostFunction function, AliasPolicy policy, DomainUse domain = {},
             std::vector<DynamicUse> dynamic = {});
  void execute() const;

  const Kind kind;
  const std::string label;
  const std::vector<Use> uses;
  const HostFunction function;
  const DomainUse domain;
  const std::vector<DynamicUse> dynamic;
  std::size_t read_bytes = 0;
  std::size_t write_bytes = 0;
  std::size_t staging_bytes = 0;
};

struct Step {
  Command command;
  std::vector<std::size_t> predecessors;
};

void validate_options(const Options& options);
void require_controller();
std::shared_ptr<Pool> capture_pool(const Stream& stream);

struct Endpoint {
  Stream stream;
  Command command;
  std::vector<Ticket> after;
};

/// Atomically enqueue one producer and a dependent consumer in distinct contexts.
std::pair<Ticket, Ticket> relay(const Endpoint& source, const Endpoint& destination);

/// Multi-command batches must be topological and order every writable overlap.
/// Their final step must depend directly or transitively on every other step.
std::vector<Ticket> submit_batch(const Stream& stream, const std::vector<Step>& steps,
                                 const std::vector<Ticket>& after);

} // namespace aigpu::b2::detail

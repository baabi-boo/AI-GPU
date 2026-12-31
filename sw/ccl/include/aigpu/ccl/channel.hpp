// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/resident.hpp>

#include <future>

namespace aigpu::ccl::resident {

struct ChannelLimits {
  std::size_t operations = 64;
  std::size_t input_bytes = 256 * 1024 * 1024;
  std::size_t dependencies = 256;
};

/// The input budget charges each retained slice at its declared size.
/// Bindings, native page rounding, results held by the caller and the
/// channel's socket buffers have independent lifetimes and budgets.
struct ChannelStats {
  std::uint64_t accepted = 0;
  std::uint64_t completed = 0;
  std::uint64_t failed = 0;
  std::uint64_t skipped = 0;
  std::size_t pending = 0;
  std::size_t input_bytes = 0;
  std::size_t dependencies = 0;
  std::size_t peak_pending = 0;
  std::size_t peak_input_bytes = 0;
  std::size_t peak_dependencies = 0;
  bool accepting = true;
  bool active = false;
  bool aborted = false;
};

/// A shared result and its channel-local submission number. Waiting
/// does not cancel a call. The result outlives the progress thread.
class Pending final {
public:
  std::uint64_t id() const;
  bool ready() const;
  bool wait_for(std::chrono::milliseconds timeout) const;
  Result get() const;

private:
  friend class Channel;
  Pending(std::uint64_t id, std::shared_future<Result> completion);
  std::uint64_t id_;
  std::shared_future<Result> completion_;
};

/// Dedicated FIFO progress for one communicator rank. This worker can
/// wait on a peer while the application issues other device work. Once
/// submitted, calls retain their prepared dispatch, inputs and explicit
/// event dependencies. Do not use the communicator separately or issue
/// unordered writes to the retained operands.
class Channel final {
public:
  explicit Channel(transport::Communicator comm, ChannelLimits limits = {});
  Channel(Channel&&) noexcept;
  Channel& operator=(Channel&&) noexcept;
  ~Channel();
  Channel(const Channel&) = delete;
  Channel& operator=(const Channel&) = delete;

  /// Backpressure rejects an entry before assigning a submission ID.
  /// The collective timeout starts when the operation becomes active.
  Pending submit(Prepared prepared, native::Buffer input, transport::Call call = {},
                 native::WaitList after = {}) const;
  ChannelStats stats() const;

  /// Stop accepting work, drain the FIFO and join the progress thread.
  /// Idempotent and safe with concurrent calls to close or abort.
  void close() const;

  /// Permanently abort the communicator. Unstarted work completes with
  /// Code::aborted. Active device commands cannot be preempted. Calling
  /// close() afterwards joins the worker. Abandoning a channel with
  /// pending work aborts and joins it.
  void abort() const;

private:
  struct State;
  State& checked() const;
  std::unique_ptr<State> state_;
};

} // namespace aigpu::ccl::resident

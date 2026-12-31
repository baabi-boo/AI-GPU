// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/transport.hpp>

#include <string_view>

namespace aigpu::ccl::transport {

/// Launch a trusted, local executable directly. No PATH lookup or shell
/// expansion. The child inherits the parent's environment and stdio.
struct Worker {
  std::string executable;
  std::vector<std::string> arguments;
  std::string directory{};
};

enum class Stop {
  complete,
  worker_failure,
  timeout,
  cancelled
};

struct Exit {
  Rank rank;
  int pid;
  int code;   // Normal exit code, or -1 for a signal.
  int signal; // Zero for a normal exit.

  bool success() const noexcept;
};

struct JobReport {
  Stop reason;
  std::vector<Exit> workers;
  std::uint64_t elapsed_ns;

  bool success() const noexcept;
};

/// Linux process group for a private local collective mesh. The launcher
/// must own child reaping. Do not install an independent SIGCHLD reaper.
class Job final {
public:
  /// One worker per rank. The startup descriptor argument is appended
  /// after all caller arguments. Each child must consume it exactly once.
  static Job launch(std::uint64_t epoch, const std::vector<Worker>& workers,
                    std::size_t socket_bytes = 0);

  /// In a newly launched child, pass the final argument supplied by
  /// launch(). Successful attachment closes its inherited descriptors.
  static Communicator join(std::string_view argument, Limits limits = {});

  Job(Job&&) noexcept;
  Job& operator=(Job&&) noexcept;
  Job(const Job&) = delete;
  Job& operator=(const Job&) = delete;
  ~Job();

  Rank size() const noexcept;
  /// Wake an active wait or mark the next wait for cancellation.
  void cancel() const;

  /// Only one active waiter. On timeout, cancellation or a nonzero
  /// exit, send SIGTERM to remaining workers and SIGKILL after grace.
  /// Final process reaping can outlast the timeout. Abandoning a live
  /// Job sends SIGKILL to all remaining workers and reaps them.
  JobReport wait(std::chrono::milliseconds timeout,
                 std::chrono::milliseconds grace = std::chrono::milliseconds(250));

private:
  struct State;
  explicit Job(std::unique_ptr<State> state);
  std::unique_ptr<State> state_;
};

} // namespace aigpu::ccl::transport

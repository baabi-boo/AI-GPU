// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/transport.hpp>
#include "../src/common.hpp"

#include <atomic>
#include <mutex>

namespace aigpu::ccl::transport::internal {

using detail::require;
using detail::invariant;
using Clock = std::chrono::steady_clock;

[[noreturn]] void system_error(const char* operation, int error);

class Descriptor final {
public:
  Descriptor() = default;
  explicit Descriptor(int value) noexcept;
  Descriptor(Descriptor&& other) noexcept;
  Descriptor& operator=(Descriptor&& other) noexcept;
  Descriptor(const Descriptor&) = delete;
  Descriptor& operator=(const Descriptor&) = delete;
  ~Descriptor();

  int get() const noexcept;
  void interrupt() const noexcept;

private:
  int value_ = -1;
};

using Row = std::vector<Descriptor>;
Row duplicate(Rank rank, const std::vector<int>& descriptors);

struct Session final {
  Session(Rank rank, Row sockets, std::uint64_t epoch, Limits limits);
  Rank size() const noexcept;
  Progress progress() const;
  std::uint64_t begin();
  void commit();
  void fail() noexcept;
  void abort() noexcept;

  const Rank rank;
  const Row sockets;
  const std::uint64_t epoch;
  const Limits limits;
  std::atomic<bool> aborted{false};

private:
  mutable std::mutex mutex_;
  std::uint64_t completed_ = 0;
  bool active_ = false;
};

/// Blocking semantics over nonblocking per-call send/receive. Do not
/// change file status flags on duplicated or inherited descriptors.
class Connection final {
public:
  Connection(Session& session, Clock::time_point deadline, Traffic& counters) noexcept;

  void checkpoint() const;
  void send(Rank peer, const void* data, std::size_t bytes);
  void receive(Rank peer, void* data, std::size_t bytes);
  void send_descriptors(Rank peer, const std::vector<int>& sockets);
  Row receive_descriptors(Rank peer, std::size_t expected);

private:
  void wait(int socket, bool writing);
  int descriptor(Rank peer) const;

  Session& session_;
  const Clock::time_point deadline_;
  Traffic& counters_;
};

} // namespace aigpu::ccl::transport::internal

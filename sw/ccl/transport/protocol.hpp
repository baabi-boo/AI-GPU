// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "encoding.hpp"

#include <array>

namespace aigpu::ccl::transport::internal {

enum class OperationKind : std::uint8_t {
  barrier = 1,
  gather = 2,
  lengths = 3,
  counts = 4,
  execute = 5,
  split = 6
};

enum class Message : std::uint8_t {
  hello = 1,
  arrive = 2,
  release = 3,
  manifest = 4,
  start = 5,
  data = 6,
  ready = 7,
  commit = 8,
  metadata = 9,
  directory = 10,
  subgroup = 11
};

struct Identity {
  Message message;
  OperationKind operation;
  std::uint64_t epoch;
  std::uint64_t sequence;
  std::uint64_t tag;
  Rank ranks;
  Rank source;
  Rank destination;
  std::uint64_t event;
};

using Header = std::array<std::uint8_t, 64>;
struct Payload {
  std::uint32_t bytes;
  std::uint32_t checksum;
};

Header encode(const Identity& identity, Payload body);
Payload decode(Header header, const Identity& expected);
std::uint32_t checksum(Input payload);

struct ProgramData {
  TensorPlan tensor;
  Bytes manifest;
  std::size_t largest_packet = 0;
  Shape combined;
  std::size_t combined_total = 0;
};

/// One owner holds a session from sequence reservation until its final
/// decision. Every exceptional return abandons this stream generation.
class Transaction final {
public:
  Transaction(std::shared_ptr<Session> session, Call call, OperationKind kind);
  ~Transaction();
  Transaction(const Transaction&) = delete;
  Transaction& operator=(const Transaction&) = delete;

  Rank rank() const noexcept;
  Rank size() const noexcept;
  const Limits& limits() const noexcept;
  const Traffic& traffic() const noexcept;

  void checkpoint() const;
  void initialize();
  void synchronize();
  void send(Rank peer, Message message, Input payload = {}, std::uint64_t event = 0);
  Bytes receive(Rank peer, Message message, std::size_t bytes = 0);
  void packet(Rank peer, Bytes& scratch, std::size_t bytes, std::uint64_t event);
  Bytes variable(Rank peer, Message message, std::size_t limit);
  void assign(Rank peer, const std::vector<int>& sockets);
  Row accept(Rank peer, std::size_t expected);
  Report finish();

private:
  Identity identity(Rank source, Rank destination, Message message, std::uint64_t event) const;
  void read(Rank peer, Message message, std::uint64_t event, Bytes& response,
            std::size_t count, bool exact);

  const std::shared_ptr<Session> session_;
  const OperationKind operation_;
  const std::uint64_t tag_;
  const Clock::time_point started_;
  Traffic counters_;
  Connection stream_;
  const std::uint64_t sequence_;
  bool complete_ = false;
};

std::vector<Bytes> share(Transaction& transaction, Input local);

} // namespace aigpu::ccl::transport::internal

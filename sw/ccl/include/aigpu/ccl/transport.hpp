// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/tensor.hpp>

#include <chrono>
#include <optional>

namespace aigpu::ccl::transport {

/// Host-only, connected AF_UNIX stream transport. One endpoint is
/// required per remote rank. The local entry in a descriptor row is -1.
class Mesh final {
public:
  /// Create private, close-on-exec pairs. socket_bytes requests a kernel
  /// buffer size in each direction, with zero selecting the OS default.
  static Mesh create(Rank ranks, std::size_t socket_bytes = 0);
  Mesh(Mesh&&) noexcept;
  Mesh& operator=(Mesh&&) noexcept;
  Mesh(const Mesh&) = delete;
  Mesh& operator=(const Mesh&) = delete;
  ~Mesh();

  Rank size() const noexcept;
  /// Borrowed descriptors. Close this mesh after every rank has either
  /// attached or inherited its own descriptors.
  std::vector<int> descriptors(Rank rank) const;
  void close() noexcept;

private:
  friend class Communicator;
  struct State;
  explicit Mesh(std::unique_ptr<State> state);
  std::unique_ptr<State> state_;
};

struct Limits {
  std::size_t packet_bytes = 16 * 1024 * 1024;
  std::size_t agreement_bytes = 16 * 1024 * 1024;
  std::size_t metadata_bytes = 64 * 1024;
  std::size_t gathered_bytes = 4 * 1024 * 1024;

  void validate() const;
};

/// The same user tag and operation kind are required at every rank.
/// The local timeout covers the entire invocation. Socket waits use a
/// steady-clock deadline. Local arithmetic observes it at phase boundaries.
struct Call {
  std::uint64_t tag = 0;
  std::chrono::milliseconds timeout{30000};
};

struct Progress {
  std::uint64_t completed;
  bool active;
  bool aborted;
};

/// Local, actual stream traffic. Bytes include frame headers and all
/// control records. Data payloads count collective transfer bodies only.
struct Traffic {
  std::uint64_t sent_frames = 0;
  std::uint64_t received_frames = 0;
  std::uint64_t sent_bytes = 0;
  std::uint64_t received_bytes = 0;
  std::uint64_t sent_payload = 0;
  std::uint64_t received_payload = 0;
  std::uint64_t send_waits = 0;
  std::uint64_t receive_waits = 0;
};

struct Report {
  std::uint64_t epoch;
  std::uint64_t sequence;
  std::uint64_t tag;
  std::uint64_t elapsed_ns;
  Traffic traffic;
};

struct Metadata {
  std::vector<Bytes> records;
  Report report;
};

struct Partitions {
  Shape lengths;
  Report report;
};

struct Outcome {
  Result local;
  Statistics global;
  Report report;
};

namespace internal {
struct ProgramData;
struct Session;
class Exchange;
}

/// Reusable canonical description for exact plan agreement across
/// ranks. A program retains the tensor schedule, topology and manifest.
class Program final {
public:
  static Program prepare(TensorPlan plan, std::size_t max_bytes = Limits{}.agreement_bytes);
  const TensorPlan& tensor() const;
  std::size_t agreement_bytes() const;
  std::size_t largest_packet() const;

private:
  friend class internal::Exchange;
  explicit Program(std::shared_ptr<const internal::ProgramData> state);
  const internal::ProgramData& checked() const;
  std::shared_ptr<const internal::ProgramData> state_;
};

struct Subgroup;
class PacketDriver;
struct Receipt;

/// One local rank in a group. Copies refer to the same ordered session.
/// One operation may be active at a time. Different sessions can run in
/// parallel. A failed transaction permanently aborts the session.
class Communicator final {
public:
  /// Duplicate a descriptor row. Callers release the originals promptly,
  /// and must never run other protocols on these private connections.
  static Communicator attach(Rank rank, const std::vector<int>& descriptors,
                             std::uint64_t epoch, Limits limits = {});
  /// Convenience for independent host threads in one process.
  static std::vector<Communicator> local(Rank ranks, std::uint64_t epoch,
                                         Limits limits = {}, std::size_t socket_bytes = 0);

  Rank rank() const;
  Rank size() const;
  std::uint64_t epoch() const;
  Limits limits() const;
  Progress progress() const;

  /// Interrupt active socket I/O at this rank. Recovery uses a fresh
  /// descriptor mesh and a new epoch. No application callbacks run here.
  void abort() const;
  Report barrier(Call call = {}) const;

  /// Gather a short, possibly empty byte record from every rank.
  Metadata gather(Input record, Call call = {}) const;
  /// Gather one tensor-axis length per rank.
  Partitions lengths(std::size_t local, Call call = {}) const;
  /// Gather an all-to-all source-major count matrix. Provide one row.
  Partitions counts(const Shape& destinations, Call call = {}) const;

  /// Collectively form independent sessions over new sockets. Equal
  /// colors join one group, ordered by key and then parent rank. A
  /// missing color participates in the split but joins no child.
  Subgroup split(std::uint64_t epoch, std::optional<std::uint32_t> color,
                 std::uint32_t key = 0, Call call = {}) const;

  /// Exchange exact manifests, then drive the local Participant. Returns
  /// only after rank zero has collected all ready reports. No distributed
  /// rollback is possible if peers disconnect during the final decision.
  Outcome execute(const Program& program, Input input, Call call = {}) const;
  Outcome execute(const TensorPlan& plan, Input input, Call call = {}) const;

  /// Supply an alternative local implementation of the same wire
  /// operations. Include driver.hpp for the callback and receipt types.
  /// A driver exception aborts this session and propagates to the caller.
  Receipt drive(const Program& program, PacketDriver& driver, Call call = {}) const;

private:
  explicit Communicator(std::shared_ptr<internal::Session> session);
  const std::shared_ptr<internal::Session>& checked() const;
  std::shared_ptr<internal::Session> session_;
};

struct Subgroup {
  std::optional<Communicator> child;
  /// Child rank to parent rank mapping, suitable for Topology::subset.
  std::vector<Rank> members;
  Report report;
};

} // namespace aigpu::ccl::transport

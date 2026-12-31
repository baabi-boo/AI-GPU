// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/profile.hpp>

namespace aigpu::b2 {

namespace detail {
class Recipe;
class Program;
class RunMap;
class Recording;
struct Identity;
struct NodeAccess;
}

/// Node handles retain a graph identity without keeping its command buffers alive.
class Node final {
public:
  Node() noexcept = default;
  bool valid() const noexcept;
  std::size_t index() const;
  bool operator==(const Node& other) const noexcept;
  bool operator!=(const Node& other) const noexcept;

private:
  friend struct detail::NodeAccess;
  Node(std::shared_ptr<const detail::Identity> identity, std::size_t index);

  std::shared_ptr<const detail::Identity> identity_;
  std::size_t index_ = 0;
};

enum class HazardPolicy : std::uint8_t {
  reject,
  infer
};

struct GraphOptions {
  HazardPolicy hazards = HazardPolicy::reject;
  bool reduce_transitive = true;
};

struct NodeInfo {
  Node node;
  std::string label;
  Kind kind;
  std::size_t level;
  std::size_t staging_bytes;
  bool critical;
  std::vector<Node> predecessors;
  std::vector<Node> inferred;
};

struct GraphStats {
  std::size_t nodes = 0;
  std::size_t queue_slots = 0;
  std::size_t declared_edges = 0;
  std::size_t inferred_edges = 0;
  std::size_t execution_edges = 0;
  std::size_t levels = 0;
  std::size_t max_level_width = 0;
  std::size_t distinct_allocations = 0;
  std::size_t distinct_bytes = 0;
  std::size_t read_bytes = 0;
  std::size_t written_bytes = 0;
  std::size_t max_staging_bytes = 0;
};

/// A complete snapshot. Nodes are listed in their execution plan order.
struct GraphInfo {
  std::uint64_t generation;
  GraphStats stats;
  std::vector<NodeInfo> nodes;
  std::vector<Node> roots;
  std::vector<Node> sinks;
};

struct Patch {
  Node node;
  Command command;
};

struct NodeTiming {
  Node node;
  Profile profile;
  std::uint64_t duration_ns;
  std::uint64_t predecessor_wait_ns;
  std::uint64_t other_wait_ns;
  std::uint64_t path_to_finish_ns;
  std::uint64_t slack_ns;
};

struct GraphProfile {
  std::uint64_t generation;
  TimelineStats total;
  std::vector<NodeTiming> nodes;
  std::vector<Node> critical_path;
  std::uint64_t critical_work_ns;
};

class GraphRun final {
public:
  std::uint64_t generation() const;
  Ticket ticket(Node node) const;
  Ticket completion() const;
  Completion wait() const;

  /// A completed run's weighted paths. Pending runs report busy.
  GraphProfile profile() const;

  /// Cancels unclaimed work and returns the number of accepted cancellation requests.
  std::size_t cancel_pending() const;

private:
  friend class Executable;
  GraphRun(std::shared_ptr<const detail::RunMap> map, std::vector<Ticket> tickets) noexcept;

  std::shared_ptr<const detail::RunMap> map_;
  std::vector<Ticket> tickets_;
};

/// Copying shares updates. A fork starts an independent update history.
class Executable final {
public:
  std::uint64_t generation() const;
  GraphInfo info() const;
  std::string dot() const;
  Executable fork() const;

  /// Replaces compatible commands as a unit. Stale generations fail with busy.
  std::uint64_t update(std::uint64_t expected_generation, std::vector<Patch> changes) const;

  /// Atomically admits one full graph snapshot into the target stream.
  GraphRun launch(const Stream& stream, const std::vector<Ticket>& after = {}) const;

private:
  friend class Graph;
  explicit Executable(std::shared_ptr<detail::Program> program);

  detail::Program& checked() const;
  std::shared_ptr<detail::Program> program_;
};

/// Mutable single-caller DAG builder. Instantiation takes an independent snapshot.
class Graph final {
public:
  Graph();
  ~Graph();
  Graph(Graph&&) noexcept;
  Graph& operator=(Graph&&) noexcept;
  Graph(const Graph&) = delete;
  Graph& operator=(const Graph&) = delete;

  Node add(Command command, const std::vector<Node>& after = {});
  void connect(Node before, Node after);
  void disconnect(Node before, Node after);
  std::size_t size() const;
  Command command(Node node) const;
  std::vector<Node> predecessors(Node node) const;
  Executable instantiate(const GraphOptions& options = {}) const;

private:
  detail::Recipe& checked() const;
  std::unique_ptr<detail::Recipe> recipe_;
};

/// Explicit, single-threaded stream recording. Only calls through Capture are recorded.
class Capture final {
public:
  explicit Capture(const Stream& origin);
  ~Capture();
  Capture(Capture&&) noexcept;
  Capture& operator=(Capture&&) noexcept;
  Capture(const Capture&) = delete;
  Capture& operator=(const Capture&) = delete;

  Node submit(const Stream& stream, Command command);
  Node record(const Stream& stream);
  Node wait(const Stream& stream, Node event);
  Node barrier(const std::vector<Stream>& streams);

  /// The origin must join all recorded branches before finishing.
  Graph finish();
  bool active() const noexcept;
  void abort();

private:
  detail::Recording& checked() const;
  std::unique_ptr<detail::Recording> recording_;
};

} // namespace aigpu::b2

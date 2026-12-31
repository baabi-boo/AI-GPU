// SPDX-License-Identifier: Apache-2.0
#include "graph_internal.hpp"

#include <bitset>
#include <map>
#include <thread>

namespace aigpu::b2::detail {

class Recording final {
public:
  explicit Recording(const Stream& origin)
      : owner_(std::this_thread::get_id())
      , pool_(capture_pool(origin))
      , origin_(origin.id()) {}

  void check_thread() const {
    require(owner_ == std::this_thread::get_id(), Code::busy, "capture belongs to another thread");
  }

  Node add(const Stream& stream, Command command, std::vector<Node> dependencies = {}) {
    check_stream(stream);
    const auto& domain = Access::definition(command)->domain;
    require(!domain.owner || domain.owner->pool == pool_,
            Code::wrong_context, "foreign capture domain");
    for (const auto& use : command.uses()) {
      require(use.buffer.active(), Code::retired, "retired capture argument");
      require(Access::owner(use.buffer)->pool == pool_,
              Code::wrong_context, "foreign capture argument");
    }
    auto next = tails_;
    auto& tail = next[stream.id()];
    append(dependencies, tail);
    auto node = graph.add(std::move(command), dependencies);
    tail = node;
    tails_.swap(next);
    return node;
  }

  Node barrier(const std::vector<Stream>& streams) {
    require(streams.size() >= 2 && streams.size() <= max_nodes,
            Code::invalid_argument, "barrier requires two or more participating streams");
    auto next = tails_;
    std::vector<Node> dependencies;
    std::vector<std::uint64_t> ids;
    ids.reserve(streams.size());
    for (const auto& stream : streams) {
      check_stream(stream);
      ids.push_back(stream.id());
      append(dependencies, next[stream.id()]);
    }
    std::sort(ids.begin(), ids.end());
    require(std::adjacent_find(ids.begin(), ids.end()) == ids.end(),
            Code::invalid_argument, "duplicate stream in barrier");
    auto node = graph.add(Command::marker("barrier"), dependencies);
    for (auto id : ids) {
      next.find(id)->second = node;
    }
    tails_.swap(next);
    return node;
  }

  void validate_join() const {
    auto origin = tails_.find(origin_);
    require(origin != tails_.end(), Code::invalid_argument, "capture origin has no commands");
    std::bitset<max_nodes> joined;
    std::vector<Node> stack{origin->second};
    while (!stack.empty()) {
      auto node = stack.back();
      stack.pop_back();
      if (!joined.test(node.index())) {
        joined.set(node.index());
        for (auto source : graph.predecessors(node)) {
          stack.push_back(source);
        }
      }
    }
    require(joined.count() == graph.size(), Code::invalid_argument, "unjoined capture branch");
  }

  Graph graph;

private:
  void check_stream(const Stream& stream) const {
    require(capture_pool(stream) == pool_, Code::wrong_context, "foreign capture stream");
  }

  static void append(std::vector<Node>& nodes, const Node& tail) {
    if (tail.valid() && std::find(nodes.begin(), nodes.end(), tail) == nodes.end()) {
      nodes.push_back(tail);
    }
  }

  const std::thread::id owner_;
  const std::shared_ptr<Pool> pool_;
  const std::uint64_t origin_;
  std::map<std::uint64_t, Node> tails_;
};

} // namespace aigpu::b2::detail

namespace aigpu::b2 {

Capture::Capture(const Stream& origin)
    : recording_(std::make_unique<detail::Recording>(origin)) {}

Capture::Capture(Capture&&) noexcept = default;
Capture& Capture::operator=(Capture&&) noexcept = default;
Capture::~Capture() = default;

detail::Recording& Capture::checked() const {
  detail::require(active(), Code::invalid_handle, "inactive capture");
  recording_->check_thread();
  return *recording_;
}

Node Capture::submit(const Stream& stream, Command command) {
  return checked().add(stream, std::move(command));
}

Node Capture::record(const Stream& stream) {
  return checked().add(stream, Command::marker("record"));
}

Node Capture::wait(const Stream& stream, Node event) {
  return checked().add(stream, Command::marker("wait"), {event});
}

Node Capture::barrier(const std::vector<Stream>& streams) {
  return checked().barrier(streams);
}

Graph Capture::finish() {
  auto& state = checked();
  state.validate_join();
  Graph result = std::move(state.graph);
  recording_.reset();
  return result;
}

bool Capture::active() const noexcept {
  return recording_ != nullptr;
}

void Capture::abort() {
  if (active()) {
    recording_->check_thread();
    recording_.reset();
  }
}

} // namespace aigpu::b2

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/graph.hpp>
#include "internal.hpp"
#include <mutex>

namespace aigpu::b2::detail {

constexpr std::size_t max_nodes = 4096;
constexpr std::size_t max_edges = 1048576;
constexpr std::size_t max_uses = 65536;

struct Identity {};

struct NodeAccess {
  static Node node(const std::shared_ptr<const Identity>& identity, std::size_t index) {
    return Node(identity, index);
  }

  static std::size_t index(const Node& node, const std::shared_ptr<const Identity>& identity,
                           std::size_t count) {
    require(node.valid() && node.identity_ == identity && node.index_ < count,
            Code::invalid_handle, "node is not part of this graph revision");
    return node.index_;
  }
};

struct Declaration {
  Command command;
  std::vector<std::size_t> dependencies;
};

class Recipe final {
public:
  Recipe();
  Node add(Command command, const std::vector<Node>& after);
  void connect(Node before, Node after);
  void disconnect(Node before, Node after);
  std::size_t index(Node node) const;
  Node node(std::size_t index) const;
  std::vector<Node> nodes(const std::vector<std::size_t>& indices) const;
  void patch(std::vector<Patch> changes);

  const std::shared_ptr<const Identity> identity;
  std::vector<Declaration> declarations;
  std::size_t edges = 0;
  std::size_t uses = 0;
};

class RunMap final {
public:
  RunMap(const Recipe& recipe, std::uint64_t generation);
  std::size_t step(Node node) const;

  const std::shared_ptr<const Identity> identity;
  const std::uint64_t generation;
  std::vector<std::size_t> positions;
  std::vector<std::vector<std::uint16_t>> parents;
};

struct Plan {
  Plan(Recipe recipe, GraphOptions options, std::uint64_t generation);

  const Recipe recipe;
  const GraphOptions options;
  std::vector<Step> steps;
  std::shared_ptr<const RunMap> mapping;
  GraphInfo info{};
};

class Program final {
public:
  explicit Program(std::shared_ptr<const Plan> initial);
  std::shared_ptr<const Plan> snapshot() const;
  std::uint64_t update(std::uint64_t expected, std::vector<Patch> changes);

private:
  mutable std::mutex mutex_;
  std::shared_ptr<const Plan> plan_;
};

} // namespace aigpu::b2::detail

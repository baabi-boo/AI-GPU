// SPDX-License-Identifier: Apache-2.0
#include "graph_internal.hpp"

#include <bitset>
#include <map>
#include <queue>
#include <sstream>

namespace aigpu::b2::detail {

namespace {

using Nodes = std::bitset<max_nodes>;

[[noreturn]] void reject_cycle(const Recipe& recipe, const std::vector<std::size_t>& incoming) {
  auto cursor = static_cast<std::size_t>(
      std::find_if(incoming.begin(), incoming.end(), [](auto count) { return count != 0; })
      - incoming.begin());
  std::vector<std::size_t> path;
  Nodes seen;
  // Unresolved nodes after Kahn's algorithm always have an unresolved predecessor.
  while (!seen.test(cursor)) {
    seen.set(cursor);
    path.push_back(cursor);
    const auto& deps = recipe.declarations[cursor].dependencies;
    cursor = *std::find_if(deps.begin(), deps.end(), [&](auto parent) {
      return incoming[parent] != 0;
    });
  }
  std::ostringstream diagnostic;
  diagnostic << "dependency cycle";
  for (auto it = std::find(path.begin(), path.end(), cursor); it != path.end(); ++it) {
    diagnostic << " n" << *it << " <-";
  }
  diagnostic << " n" << cursor;
  throw Error(Code::invalid_argument, diagnostic.str());
}

std::vector<std::size_t> topological_order(const Recipe& recipe) {
  const auto count = recipe.declarations.size();
  std::vector<std::size_t> order;
  order.reserve(count);
  std::priority_queue<std::size_t, std::vector<std::size_t>, std::greater<>> ready;
  std::vector<std::vector<std::size_t>> edges(count);
  std::vector<std::size_t> incoming(count);
  for (std::size_t node = 0; node < count; ++node) {
    const auto& parents = recipe.declarations[node].dependencies;
    incoming[node] = parents.size();
    for (auto parent : parents) {
      edges[parent].push_back(node);
    }
    if (parents.empty()) {
      ready.push(node);
    }
  }
  while (!ready.empty()) {
    auto node = ready.top();
    ready.pop();
    order.push_back(node);
    for (auto successor : edges[node]) {
      if (--incoming[successor] == 0) {
        ready.push(successor);
      }
    }
  }
  if (order.size() != count) {
    reject_cycle(recipe, incoming);
  }
  return order;
}

struct Range {
  std::size_t first;
  std::size_t last;
  std::size_t step;
  bool writer;
};

struct Index {
  Nodes insert(const Definition& definition, std::size_t step) {
    Nodes result;
    const auto& domain = definition.domain;
    if (domain.owner) {
      check_pool(domain.owner->pool.get());
      auto& active = domains[domain.owner.get()];
      result |= active.writers;
      if (domain.write) {
        result |= active.readers;
        active.writers.set(step);
      } else {
        active.readers.set(step);
      }
    }
    for (const auto& use : definition.uses) {
      const auto& buffer = use.buffer;
      require(buffer.active(), Code::retired, "retired graph argument");
      const auto& owner = Access::owner(buffer);
      check_pool(owner->pool.get());
      auto& ranges = by_allocation[buffer.allocation_id()];
      Range current{buffer.offset(), buffer.offset() + buffer.size(), step, use.mode != Mode::read};
      for (const auto& other : ranges) {
        if ((current.writer || other.writer) && other.first < current.last
            && current.first < other.last && other.step != step) {
          result.set(other.step);
        }
      }
      ranges.push_back(current);
    }
    return result;
  }

  void summarize(GraphStats& stats) {
    stats.distinct_allocations = by_allocation.size();
    for (auto& entry : by_allocation) {
      auto& ranges = entry.second;
      std::sort(ranges.begin(), ranges.end(), [](const Range& a, const Range& b) {
        return a.first < b.first;
      });
      std::size_t covered = 0;
      for (const auto& range : ranges) {
        if (range.last > covered) {
          const auto bytes = range.last - std::max(covered, range.first);
          stats.distinct_bytes = checked_add(stats.distinct_bytes, bytes);
          covered = range.last;
        }
      }
    }
  }

  void check_pool(const Pool* candidate) {
    if (pool == nullptr) {
      pool = candidate;
    }
    require(pool == candidate, Code::wrong_context, "mixed graph contexts");
  }

  struct Accesses {
    Nodes readers;
    Nodes writers;
  };

  const Pool* pool = nullptr;
  std::map<const Domain*, Accesses> domains;
  std::map<std::uint64_t, std::vector<Range>> by_allocation;
};

class Planner {
public:
  Planner(const Recipe& recipe, GraphOptions options)
      : recipe_(recipe)
      , options_(options)
      , order_(topological_order(recipe))
      , ancestors_(order_.size()) {}

  void compile(Plan& plan, std::uint64_t generation) {
    auto mapping = std::make_shared<RunMap>(recipe_, generation);
    static_assert(max_nodes <= std::numeric_limits<std::uint16_t>::max());
    mapping->parents.reserve(order_.size());
    auto& info = plan.info;
    auto& stats = info.stats;
    info.generation = generation;
    stats.nodes = order_.size();
    stats.declared_edges = recipe_.edges;
    std::vector<std::size_t> widths(order_.size());
    plan.steps.reserve(order_.size() + 1);
    info.nodes.reserve(order_.size());
    Index index;
    for (std::size_t i = 0; i < order_.size(); ++i) {
      auto id = order_[i];
      mapping->positions[id] = i;
      const auto& declaration = recipe_.declarations[id];
      auto& command = declaration.command;
      const auto& definition = *Access::definition(command);
      NodeInfo node{recipe_.node(id), definition.label, definition.kind, 0,
                    definition.staging_bytes, false, {}, {}};
      Nodes declared;
      for (auto parent : declaration.dependencies) {
        declared.set(mapping->positions[parent]);
      }
      Nodes hazards = index.insert(definition, i);
      auto parents = dependencies(i, declared, hazards, node);
      for (auto parent : parents) {
        node.level = std::max(node.level, info.nodes[parent].level + 1);
      }
      if (parents.empty()) {
        info.roots.push_back(node.node);
      }
      stats.execution_edges = checked_add(stats.execution_edges, parents.size());
      require(stats.execution_edges <= max_edges, Code::out_of_range, "compiled graph edge capacity");
      stats.inferred_edges += node.inferred.size();
      stats.max_level_width = std::max(stats.max_level_width, ++widths[node.level]);
      stats.levels = std::max(stats.levels, node.level + 1);
      stats.read_bytes = checked_add(stats.read_bytes, definition.read_bytes);
      stats.written_bytes = checked_add(stats.written_bytes, definition.write_bytes);
      stats.max_staging_bytes = std::max(stats.max_staging_bytes, definition.staging_bytes);
      mapping->parents.emplace_back(parents.begin(), parents.end());
      info.nodes.push_back(std::move(node));
      plan.steps.push_back({command, std::move(parents)});
    }
    index.summarize(stats);
    finish(plan);
    plan.mapping = std::move(mapping);
  }

private:
  std::vector<std::size_t> dependencies(std::size_t step, const Nodes& declared,
                                        const Nodes& hazards, NodeInfo& node) {
    std::vector<std::size_t> chosen;
    auto& covered = ancestors_[step];
    // Latest ancestors first make the transitive reduction deterministic.
    for (std::size_t i = step; i > 0;) {
      --i;
      const bool explicit_edge = declared.test(i);
      if (covered.test(i) && (options_.reduce_transitive || !explicit_edge)) {
        continue;
      }
      if (!explicit_edge && !hazards.test(i)) {
        continue;
      }
      auto source = recipe_.node(order_[i]);
      if (!explicit_edge) {
        if (options_.hazards == HazardPolicy::reject) {
          std::ostringstream diagnostic;
          diagnostic << "unordered writable overlap between n" << source.index()
                     << " and n" << node.node.index();
          throw Error(Code::invalid_argument, diagnostic.str());
        }
        node.inferred.push_back(source);
      }
      chosen.push_back(i);
      node.predecessors.push_back(source);
      covered.set(i);
      covered |= ancestors_[i];
    }
    std::reverse(chosen.begin(), chosen.end());
    std::reverse(node.predecessors.begin(), node.predecessors.end());
    std::reverse(node.inferred.begin(), node.inferred.end());
    return chosen;
  }

  void finish(Plan& plan) {
    auto& info = plan.info;
    std::vector<std::size_t> distance(order_.size(), 1);
    for (std::size_t i = order_.size(); i > 0;) {
      --i;
      auto& node = info.nodes[i];
      node.critical = node.level + distance[i] == info.stats.levels;
      for (auto parent : plan.steps[i].predecessors) {
        distance[parent] = std::max(distance[parent], distance[i] + 1);
      }
    }
    std::vector<std::size_t> sinks;
    for (std::size_t i = 0; i < distance.size(); ++i) {
      if (distance[i] == 1) {
        info.sinks.push_back(info.nodes[i].node);
        sinks.push_back(i);
      }
    }
    if (sinks.size() > 1) {
      plan.steps.push_back({Command::marker("graph completion"), std::move(sinks)});
    }
    info.stats.queue_slots = plan.steps.size();
  }

  const Recipe& recipe_;
  const GraphOptions options_;
  const std::vector<std::size_t> order_;
  std::vector<Nodes> ancestors_;
};

} // namespace

Plan::Plan(Recipe recipe, GraphOptions options, std::uint64_t generation)
    : recipe(std::move(recipe))
    , options(options) {
  require(!this->recipe.declarations.empty(), Code::invalid_argument, "cannot execute an empty graph");
  require(options.hazards == HazardPolicy::reject || options.hazards == HazardPolicy::infer,
          Code::invalid_argument, "unknown graph hazard policy");
  Planner(this->recipe, options).compile(*this, generation);
}

} // namespace aigpu::b2::detail

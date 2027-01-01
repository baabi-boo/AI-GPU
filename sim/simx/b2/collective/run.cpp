// SPDX-License-Identifier: Apache-2.0
#include "run.h"

#include "b2/noc/protection.h"

namespace vortex::b2::noc {

Fanout::Fanout(const Geometry& geometry, const Invocation& task, uint16_t timeout)
    : participants_(task.participants) {
  if ((participants_ >> geometry.size()) || !member(task.root)
      || !task.radix || task.radix >= max_nodes || !timeout) {
    throw std::invalid_argument("invalid collective membership, fanout or timer");
  }
  TreeCommand spec;
  spec.group = task.group;
  spec.op = task.op;
  spec.reduction = task.reduction;
  spec.type = task.type;
  spec.timeout = timeout;
  spec.slice = task.slice;
  spec.validate();
  if (spec.type > LaneType::bf16) {
    throw std::invalid_argument("reserved collective type");
  }
  Nodes<uint32_t> order{};
  order[0] = task.root;
  size_t count = 1;
  for (uint32_t n = 0; n < geometry.size(); ++n) {
    if (member(n) && n != task.root) {
      order[count++] = n;
    }
  }
  for (size_t i = 0; i < count; ++i) {
    auto& command = commands_[order[i]];
    command = spec;
    command.root = i == 0;
    if (i) {
      auto parent = order[(i - 1) / task.radix];
      auto& upstream = commands_[parent];
      upstream.members |= 1u << order[i];
      if (task.op != Collective::broadcast) {
        upstream.children = upstream.members;
      }
      command.parent = geometry.point(parent);
      command.depth = upstream.depth + 1;
      command.validate();
    }
  }
}

bool Fanout::member(uint32_t node) const {
  return node < max_nodes && (participants_ & (1u << node));
}

bool Fanout::contributes(uint32_t node) const {
  return member(node) && (commands_[node].root || commands_[node].op != Collective::broadcast);
}

const TreeCommand& Fanout::command(uint32_t node) const {
  if (!member(node)) {
    throw std::out_of_range("site is not part of this collective");
  }
  return commands_[node];
}

uint16_t Fanout::children(uint32_t node) const {
  return command(node).members;
}

namespace {

struct Plan {
  std::array<std::optional<Fanout>, collective_groups> topology;
  Nodes<uint8_t> active{};
  uint64_t initial_stalls = 0;
  uint64_t initial_blocked = 0;

  Plan(const Forest& forest, const TreeBatch& batch) {
    const auto& geometry = forest.geometry();
    if (!batch.deadline || batch.tasks.empty() || batch.tasks.size() > collective_groups) {
      throw std::invalid_argument("invalid collective batch size or deadline");
    }
    for (const auto& task : batch.tasks) {
      if (task.group >= topology.size() || topology[task.group]) {
        throw std::invalid_argument("unknown or duplicate collective group");
      }
      auto& tree = topology[task.group].emplace(geometry, task, batch.timeout);
      for (uint32_t n = 0; n < geometry.size(); ++n) {
        if (tree.member(n)) {
          active[n] |= 1u << task.group;
        }
      }
    }
    auto& platform = SimPlatform::instance();
    if (!platform.idle() || forest.busy()) {
      throw std::logic_error("collectives require a drained platform");
    }
    if (platform.cycles() > UINT64_MAX - batch.deadline - 64) {
      throw std::overflow_error("collective clock range exhausted");
    }
    for (uint32_t n = 0; n < geometry.size(); ++n) {
      const auto& site = forest[n];
      require_unbound(site.configuration);
      require_unbound(site.contributions);
      initial_stalls += site.stalls();
    }
    initial_blocked = forest.bus().blocked();
  }

  const Fanout& for_group(uint8_t group) const {
    return topology.at(group).value();
  }
};

bool post(Forest& forest, const Fanout& tree, const Invocation& task, bool configure) {
  // An all-site launch ensures that a leaf cannot arrive before its
  // parent's local contribution and overwrite it on the same edge.
  for (uint32_t n = 0; n < forest.geometry().size(); ++n) {
    auto& site = forest[n];
    bool blocked = configure ? tree.member(n) && site.configuration.full()
                             : tree.contributes(n) && site.contributions.full();
    if (blocked) {
      return false;
    }
  }
  for (uint32_t n = 0; n < forest.geometry().size(); ++n) {
    auto& site = forest[n];
    if (configure) {
      if (tree.member(n) && !site.configuration.try_send(tree.command(n))) {
        throw std::logic_error("collective configuration reservation lost");
      }
    } else if (tree.contributes(n)) {
      if (!site.contributions.try_send(Contribution{task.group, task.input[n]})) {
        throw std::logic_error("collective local reservation lost");
      }
    }
  }
  return true;
}

void mark(uint16_t& field, uint16_t bits) {
  if (field & bits) {
    throw std::logic_error("duplicate collective event");
  }
  field |= bits;
}

void observe(const Distribution& event, const Geometry& geometry,
             const Plan& plan, ForestReport& report) {
  const auto& data = event.data;
  const auto& h = data.header;
  auto group = h.id & 7;
  const auto& tree = plan.for_group(group);
  const auto& spec = tree.command(event.node);
  auto& result = report.groups[group];
  if (h.poison || h.parity != parity(h.body() << 3) || data.parity != encode(data).flit.parity
      || static_cast<unsigned>(spec.op) != ((h.id >> 4) & 3u)) {
    throw std::logic_error("invalid collective output");
  }
  if (h.multicast) {
    auto expected = spec.op == Collective::reduce_scatter ? 0 : tree.children(event.node);
    if (expected != event.recipients || tree.children(event.node) != h.receivers) {
      throw std::logic_error("incorrect collective fanout");
    }
    mark(result.sent_down, 1u << event.node);
    mark(result.received_down, event.recipients);
    if (spec.root) {
      result.result = data;
      result.root_cycle = report.elapsed;
    } else if (!result.result || (spec.op != Collective::barrier
                                 && result.result->payload != data.payload)) {
      throw std::logic_error("collective changed during distribution");
    }
  } else {
    if (spec.root || spec.op == Collective::broadcast
        || event.recipients != (1u << geometry.index(spec.parent))) {
      throw std::logic_error("invalid collective parent");
    }
    mark(result.sent_up, 1u << event.node);
  }
  ++report.transfers;
  for (auto mask = event.recipients; mask; mask &= mask - 1) {
    ++report.copies;
  }
}

void progress(const Forest& forest, const Plan& plan, ForestReport& report) {
  for (uint32_t n = 0; n < forest.geometry().size(); ++n) {
    auto flags = forest[n].engine().flags();
    if (flags.error & plan.active[n]) {
      throw std::logic_error("collective data fault");
    }
    for (unsigned group = 0; group < collective_groups; ++group) {
      unsigned bit = 1u << group;
      auto& result = report.groups[group];
      if (flags.done & bit) {
        if (!(plan.active[n] & bit)) {
          throw std::logic_error("unexpected collective completion");
        }
        mark(result.completed, 1u << n);
        result.last_done = report.elapsed;
      }
      if (flags.timeout & plan.active[n] & bit) {
        result.expired |= 1u << n;
      }
    }
  }
}

void finish(const Forest& forest, const TreeBatch& batch, const Plan& plan,
            ForestReport& report) {
  for (const auto& task : batch.tasks) {
    auto& result = report.groups[task.group];
    auto peers = task.participants & ~(1u << task.root);
    auto expected_up = task.op == Collective::broadcast ? 0 : peers;
    auto expected_down = task.op == Collective::reduce_scatter ? 0 : peers;
    unsigned distributors = 1u << task.root;
    const auto& tree = plan.for_group(task.group);
    for (uint32_t n = 0; n < forest.geometry().size(); ++n) {
      if (expected_down && tree.member(n) && tree.children(n)) {
        distributors |= 1u << n;
      }
    }
    if (!result.result || result.completed != task.participants || result.sent_up != expected_up
        || result.received_down != expected_down || result.sent_down != distributors) {
      throw std::logic_error("incomplete collective at drain");
    }
  }
  for (uint32_t n = 0; n < forest.geometry().size(); ++n) {
    report.endpoint_stalls += forest[n].stalls();
  }
  report.endpoint_stalls -= plan.initial_stalls;
  report.blocked_sources = forest.bus().blocked() - plan.initial_blocked;
}

} // namespace

ForestReport run(Forest& forest, const TreeBatch& batch, const DistributionObserver& observer) {
  Plan plan(forest, batch);
  auto& platform = SimPlatform::instance();
  ForestReport report;
  size_t setup = 0;
  size_t sent = 0;
  while (report.elapsed < batch.deadline) {
    bool configure = setup < batch.tasks.size();
    if (configure || (sent < batch.tasks.size() && (sent || platform.idle()))) {
      auto& cursor = configure ? setup : sent;
      const auto& task = batch.tasks[cursor];
      if (post(forest, plan.for_group(task.group), task, configure)) {
        ++cursor;
      } else {
        ++report.posting_stalls;
      }
    }
    platform.tick();
    ++report.elapsed;
    if (const auto& event = forest.bus().last()) {
      observe(*event, forest.geometry(), plan, report);
      if (observer) {
        observer(report.elapsed, *event);
      }
    }
    if (sent) {
      progress(forest, plan, report);
    }
    if (sent == batch.tasks.size() && !forest.busy() && platform.idle()) {
      finish(forest, batch, plan, report);
      return report;
    }
  }
  throw std::runtime_error("collective batch exceeded its deadline");
}

} // namespace vortex::b2::noc

// SPDX-License-Identifier: Apache-2.0
#include "graph.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

namespace {

GraphOptions options_from(const aigpuGraphOptions* source) {
  if (!source) {
    return {};
  }
  check_options(*source);
  auto hazards = flag(source->infer_hazards) ? HazardPolicy::infer : HazardPolicy::reject;
  return {hazards, flag(source->reduce_transitive)};
}

} // namespace

aigpuResult aigpuGraphCreate(aigpuGraph* graph) {
  return invoke([&] {
    Output<GraphBuilder>(graph).emplace();
  });
}

aigpuResult aigpuGraphSize(aigpuGraph graph, size_t* size) {
  return invoke([&] {
    output(size) = Edit<Graph>(graph)->size();
  });
}

aigpuResult aigpuGraphAdd(aigpuGraph graph, aigpuCommand command, size_t count,
                          const aigpuNode* after, aigpuNode* node) {
  return create<Node>(node, [&] {
    auto parents = objects<Node>(count, after, 4096);
    return Edit<Graph>(graph)->add(*get<Command>(command), parents);
  });
}

aigpuResult aigpuGraphConnect(aigpuGraph graph, aigpuNode before, aigpuNode after) {
  return invoke([&] {
    Edit<Graph>(graph)->connect(*get<Node>(before), *get<Node>(after));
  });
}

aigpuResult aigpuGraphDisconnect(aigpuGraph graph, aigpuNode before, aigpuNode after) {
  return invoke([&] {
    Edit<Graph>(graph)->disconnect(*get<Node>(before), *get<Node>(after));
  });
}

aigpuResult aigpuGraphGetCommand(aigpuGraph graph, aigpuNode node, aigpuCommand* result) {
  return command(result, [&] {
    return Edit<Graph>(graph)->command(*get<Node>(node));
  });
}

aigpuResult aigpuGraphPredecessors(aigpuGraph graph, aigpuNode node, size_t* count) {
  return invoke([&] {
    output(count) = Edit<Graph>(graph)->predecessors(*get<Node>(node)).size();
  });
}

aigpuResult aigpuGraphPredecessor(aigpuGraph graph, aigpuNode node, size_t position,
                                  aigpuNode* predecessor) {
  return create<Node>(predecessor, [&] {
    auto parents = Edit<Graph>(graph)->predecessors(*get<Node>(node));
    return at(parents, position);
  });
}

aigpuResult aigpuNodeIndex(aigpuNode node, size_t* index) {
  return invoke([&] {
    output(index) = get<Node>(node)->index();
  });
}

aigpuResult aigpuGraphOptionsInit(aigpuGraphOptions* options) {
  return invoke([&] {
    const GraphOptions defaults;
    output(options) = {sizeof(aigpuGraphOptions), defaults.hazards == HazardPolicy::infer,
                       defaults.reduce_transitive};
  });
}

aigpuResult aigpuGraphInstantiate(aigpuGraph graph, const aigpuGraphOptions* options,
                                  aigpuGraphExec* executable) {
  return create<Executable>(executable, [&] {
    return Edit<Graph>(graph)->instantiate(options_from(options));
  });
}

aigpuResult aigpuGraphExecGeneration(aigpuGraphExec executable, uint64_t* generation) {
  return invoke([&] {
    output(generation) = get<Executable>(executable)->generation();
  });
}

aigpuResult aigpuGraphExecFork(aigpuGraphExec executable, aigpuGraphExec* forked) {
  return create<Executable>(forked, [&] {
    return get<Executable>(executable)->fork();
  });
}

aigpuResult aigpuGraphExecUpdate(aigpuGraphExec executable, uint64_t expected,
                                 size_t count, const aigpuPatch* patches, uint64_t* generation) {
  return invoke([&] {
    auto& updated = output(generation);
    check_array(patches, count, 4096);
    auto owner = get<Executable>(executable);
    std::vector<Patch> changes;
    changes.reserve(count);
    for (std::size_t i = 0; i < count; ++i) {
      changes.push_back({*get<Node>(patches[i].node), *get<Command>(patches[i].command)});
    }
    updated = owner->update(expected, std::move(changes));
  });
}

aigpuResult aigpuGraphLaunch(aigpuGraphExec executable, aigpuStream stream, size_t wait_count,
                             const aigpuTicket* waits, aigpuGraphRun* run) {
  return create<GraphRun>(run, [&] {
    return get<Executable>(executable)->launch(*get<Stream>(stream), tickets(wait_count, waits));
  });
}

aigpuResult aigpuGraphRunGeneration(aigpuGraphRun run, uint64_t* generation) {
  return invoke([&] {
    output(generation) = get<GraphRun>(run)->generation();
  });
}

aigpuResult aigpuGraphRunTicket(aigpuGraphRun run, aigpuNode node, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<GraphRun>(run)->ticket(*get<Node>(node));
  });
}

aigpuResult aigpuGraphRunCompletion(aigpuGraphRun run, aigpuTicket* ticket) {
  return create<Ticket>(ticket, [&] {
    return get<GraphRun>(run)->completion();
  });
}

aigpuResult aigpuGraphRunCancel(aigpuGraphRun run, size_t* accepted) {
  return invoke([&] {
    auto& count = output(accepted);
    count = get<GraphRun>(run)->cancel_pending();
  });
}

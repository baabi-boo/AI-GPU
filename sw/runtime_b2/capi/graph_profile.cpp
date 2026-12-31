// SPDX-License-Identifier: Apache-2.0
#include "graph.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuGraphExecPlan(aigpuGraphExec executable, aigpuGraphPlan* plan) {
  return create<PlanSnapshot>(plan, [&] {
    // Take both representations from one revision even during updates.
    auto snapshot = get<Executable>(executable)->fork();
    return PlanSnapshot{snapshot.info(), snapshot.dot()};
  });
}

aigpuResult aigpuGraphPlanStats(aigpuGraphPlan plan, aigpuGraphStats* stats) {
  return invoke([&] {
    auto snapshot = get<PlanSnapshot>(plan);
    const auto& info = snapshot->info;
    const auto& summary = info.stats;
    output(stats) = {
        info.generation, summary.nodes, info.roots.size(), info.sinks.size(),
        summary.queue_slots, summary.declared_edges, summary.inferred_edges,
        summary.execution_edges, summary.levels, summary.max_level_width,
        summary.distinct_allocations, summary.distinct_bytes, summary.read_bytes,
        summary.written_bytes, summary.max_staging_bytes};
  });
}

aigpuResult aigpuGraphPlanDot(aigpuGraphPlan plan, char* destination, size_t capacity, size_t* bytes) {
  return invoke([&] {
    copy_text(get<PlanSnapshot>(plan)->dot, destination, capacity, bytes);
  });
}

aigpuResult aigpuGraphPlanNode(aigpuGraphPlan plan, size_t position, aigpuNode* node) {
  return create<Node>(node, [&] {
    return at(get<PlanSnapshot>(plan)->info.nodes, position).node;
  });
}

aigpuResult aigpuGraphPlanInfo(aigpuGraphPlan plan, size_t position, aigpuNodeInfo* info) {
  return invoke([&] {
    const auto owner = get<PlanSnapshot>(plan);
    const auto& node = at(owner->info.nodes, position);
    aigpuNodeInfo result{};
    result.node_index = node.node.index();
    result.level = node.level;
    result.staging_bytes = node.staging_bytes;
    result.predecessors = node.predecessors.size();
    result.inferred = node.inferred.size();
    result.critical = node.critical;
    fixed_text(result.kind, name(node.kind));
    fixed_text(result.label, node.label);
    output(info) = result;
  });
}

aigpuResult aigpuGraphPlanRoot(aigpuGraphPlan plan, size_t position, aigpuNode* root) {
  return create<Node>(root, [&] {
    return at(get<PlanSnapshot>(plan)->info.roots, position);
  });
}

aigpuResult aigpuGraphPlanSink(aigpuGraphPlan plan, size_t position, aigpuNode* sink) {
  return create<Node>(sink, [&] {
    return at(get<PlanSnapshot>(plan)->info.sinks, position);
  });
}

aigpuResult aigpuGraphPlanPredecessor(aigpuGraphPlan plan, size_t position, size_t edge,
                                      aigpuNode* predecessor) {
  return create<Node>(predecessor, [&] {
    auto snapshot = get<PlanSnapshot>(plan);
    return at(at(snapshot->info.nodes, position).predecessors, edge);
  });
}

aigpuResult aigpuGraphPlanInferred(aigpuGraphPlan plan, size_t position, size_t edge,
                                   aigpuNode* predecessor) {
  return create<Node>(predecessor, [&] {
    auto snapshot = get<PlanSnapshot>(plan);
    return at(at(snapshot->info.nodes, position).inferred, edge);
  });
}

aigpuResult aigpuGraphRunProfile(aigpuGraphRun run, aigpuGraphProfile* profile) {
  return create<GraphProfile>(profile, [&] {
    return get<GraphRun>(run)->profile();
  });
}

aigpuResult aigpuGraphProfileTiming(aigpuGraphProfile profile, aigpuGraphTiming* timing) {
  return invoke([&] {
    const auto data = get<GraphProfile>(profile);
    output(timing) = {data->generation, data->nodes.size(), data->critical_path.size(),
                      data->critical_work_ns, summary(data->total)};
  });
}

aigpuResult aigpuGraphProfileNode(aigpuGraphProfile handle, size_t position, aigpuNodeTiming* timing) {
  return invoke([&] {
    auto owner = get<GraphProfile>(handle);
    const auto& node = at(owner->nodes, position);
    output(timing) = {
        node.node.index(), profile(node.profile), node.duration_ns, node.predecessor_wait_ns,
        node.other_wait_ns, node.path_to_finish_ns, node.slack_ns};
  });
}

aigpuResult aigpuGraphProfileCritical(aigpuGraphProfile profile, size_t position, size_t* node_index) {
  return invoke([&] {
    auto owner = get<GraphProfile>(profile);
    output(node_index) = at(owner->critical_path, position).index();
  });
}

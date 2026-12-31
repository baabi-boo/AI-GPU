// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_GRAPH_H
#define AIGPU_B2_GRAPH_H

#include <aigpu/profile.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuGraph;
typedef aigpuHandle aigpuNode;
typedef aigpuHandle aigpuGraphExec;
typedef aigpuHandle aigpuGraphRun;
typedef aigpuHandle aigpuGraphPlan;
typedef aigpuHandle aigpuGraphProfile;
typedef aigpuHandle aigpuCapture;

enum {
  AIGPU_TYPE_GRAPH = 20,
  AIGPU_TYPE_NODE = 21,
  AIGPU_TYPE_GRAPH_EXEC = 22,
  AIGPU_TYPE_GRAPH_RUN = 23,
  AIGPU_TYPE_GRAPH_PLAN = 24,
  AIGPU_TYPE_GRAPH_PROFILE = 25,
  AIGPU_TYPE_CAPTURE = 26
};

typedef struct {
  size_t struct_size;
  uint32_t infer_hazards;
  uint32_t reduce_transitive;
} aigpuGraphOptions;

typedef struct {
  aigpuNode node;
  aigpuCommand command;
} aigpuPatch;

typedef struct {
  uint64_t generation;
  size_t nodes;
  size_t roots;
  size_t sinks;
  size_t queue_slots;
  size_t declared_edges;
  size_t inferred_edges;
  size_t execution_edges;
  size_t levels;
  size_t max_level_width;
  size_t distinct_allocations;
  size_t distinct_bytes;
  size_t read_bytes;
  size_t written_bytes;
  size_t max_staging_bytes;
} aigpuGraphStats;

typedef struct {
  size_t node_index;
  size_t level;
  size_t staging_bytes;
  size_t predecessors;
  size_t inferred;
  uint32_t critical;
  char kind[AIGPU_KIND_CAPACITY];
  char label[AIGPU_LABEL_CAPACITY];
} aigpuNodeInfo;

typedef struct {
  uint64_t generation;
  size_t nodes;
  size_t critical_nodes;
  uint64_t critical_work_ns;
  aigpuTimelineStats total;
} aigpuGraphTiming;

typedef struct {
  size_t node_index;
  aigpuProfile profile;
  uint64_t duration_ns;
  uint64_t predecessor_wait_ns;
  uint64_t other_wait_ns;
  uint64_t path_to_finish_ns;
  uint64_t slack_ns;
} aigpuNodeTiming;

// Concurrent operations on one mutable graph or capture may return
// AIGPU_BUSY. Nodes retain a graph identity and their insertion index.
// Instantiation leaves the graph mutable and snapshots its commands.
aigpuResult aigpuGraphCreate(aigpuGraph* graph);
aigpuResult aigpuGraphSize(aigpuGraph graph, size_t* size);
aigpuResult aigpuGraphAdd(aigpuGraph graph, aigpuCommand command, size_t count,
                          const aigpuNode* after, aigpuNode* node);
aigpuResult aigpuGraphConnect(aigpuGraph graph, aigpuNode before, aigpuNode after);
aigpuResult aigpuGraphDisconnect(aigpuGraph graph, aigpuNode before, aigpuNode after);
aigpuResult aigpuGraphGetCommand(aigpuGraph graph, aigpuNode node, aigpuCommand* command);
aigpuResult aigpuGraphPredecessors(aigpuGraph graph, aigpuNode node, size_t* count);
aigpuResult aigpuGraphPredecessor(aigpuGraph graph, aigpuNode node, size_t position,
                                  aigpuNode* predecessor);
aigpuResult aigpuNodeIndex(aigpuNode node, size_t* index);
aigpuResult aigpuGraphOptionsInit(aigpuGraphOptions* options);
aigpuResult aigpuGraphInstantiate(aigpuGraph graph, const aigpuGraphOptions* options,
                                  aigpuGraphExec* executable);

// A fork starts independent update history at the same generation. An
// update joins one atomic set of compatible patches to a known generation.
// AIGPU_BUSY reports a stale generation. Existing runs are unaffected.
aigpuResult aigpuGraphExecGeneration(aigpuGraphExec executable, uint64_t* generation);
aigpuResult aigpuGraphExecFork(aigpuGraphExec executable, aigpuGraphExec* forked);
aigpuResult aigpuGraphExecUpdate(aigpuGraphExec executable, uint64_t expected,
                                 size_t count, const aigpuPatch* patches, uint64_t* generation);
aigpuResult aigpuGraphLaunch(aigpuGraphExec executable, aigpuStream stream, size_t wait_count,
                             const aigpuTicket* waits, aigpuGraphRun* run);
aigpuResult aigpuGraphRunGeneration(aigpuGraphRun run, uint64_t* generation);
aigpuResult aigpuGraphRunTicket(aigpuGraphRun run, aigpuNode node, aigpuTicket* ticket);
aigpuResult aigpuGraphRunCompletion(aigpuGraphRun run, aigpuTicket* ticket);
aigpuResult aigpuGraphRunCancel(aigpuGraphRun run, size_t* accepted);

// Plans are immutable. Node positions follow execution order, which may
// differ from insertion indices. All returned node handles are owned.
aigpuResult aigpuGraphExecPlan(aigpuGraphExec executable, aigpuGraphPlan* plan);
aigpuResult aigpuGraphPlanStats(aigpuGraphPlan plan, aigpuGraphStats* stats);
aigpuResult aigpuGraphPlanDot(aigpuGraphPlan plan, char* destination, size_t capacity, size_t* bytes);
aigpuResult aigpuGraphPlanNode(aigpuGraphPlan plan, size_t position, aigpuNode* node);
aigpuResult aigpuGraphPlanInfo(aigpuGraphPlan plan, size_t position, aigpuNodeInfo* info);
aigpuResult aigpuGraphPlanRoot(aigpuGraphPlan plan, size_t position, aigpuNode* root);
aigpuResult aigpuGraphPlanSink(aigpuGraphPlan plan, size_t position, aigpuNode* sink);
aigpuResult aigpuGraphPlanPredecessor(aigpuGraphPlan plan, size_t position, size_t edge,
                                      aigpuNode* predecessor);
aigpuResult aigpuGraphPlanInferred(aigpuGraphPlan plan, size_t position, size_t edge,
                                   aigpuNode* predecessor);

// Profile completed runs, including failed ones. Pending runs return
// AIGPU_BUSY. Critical path entries are insertion indices.
aigpuResult aigpuGraphRunProfile(aigpuGraphRun run, aigpuGraphProfile* profile);
aigpuResult aigpuGraphProfileTiming(aigpuGraphProfile profile, aigpuGraphTiming* timing);
aigpuResult aigpuGraphProfileNode(aigpuGraphProfile profile, size_t position, aigpuNodeTiming* timing);
aigpuResult aigpuGraphProfileCritical(aigpuGraphProfile profile, size_t position, size_t* node_index);

// Explicit capture only records calls made through this object on the
// creating thread. All branches must rejoin the origin before finish.
aigpuResult aigpuCaptureBegin(aigpuStream origin, aigpuCapture* capture);
aigpuResult aigpuCaptureSubmit(aigpuCapture capture, aigpuStream stream, aigpuCommand command,
                               aigpuNode* node);
aigpuResult aigpuCaptureRecord(aigpuCapture capture, aigpuStream stream, aigpuNode* marker);
aigpuResult aigpuCaptureWait(aigpuCapture capture, aigpuStream stream, aigpuNode marker,
                             aigpuNode* node);
aigpuResult aigpuCaptureBarrier(aigpuCapture capture, size_t count, const aigpuStream* streams,
                                aigpuNode* node);
aigpuResult aigpuCaptureFinish(aigpuCapture capture, aigpuGraph* graph);
aigpuResult aigpuCaptureActive(aigpuCapture capture, uint32_t* active);
aigpuResult aigpuCaptureAbort(aigpuCapture capture);

#ifdef __cplusplus
}
#endif
#endif

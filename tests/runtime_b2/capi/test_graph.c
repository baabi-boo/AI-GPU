// SPDX-License-Identifier: Apache-2.0
#include "check.h"

#include <aigpu/graph.h>
#include <pthread.h>

static void expect_node(aigpuNode node, size_t expected) {
  size_t index;
  OK(aigpuNodeIndex(node, &index));
  CHECK(index == expected);
  DROP(node);
}

static void check_plan(aigpuGraphPlan plan) {
  aigpuGraphStats stats;
  OK(aigpuGraphPlanStats(plan, &stats));
  CHECK(stats.generation == 1 && stats.nodes == 3 && stats.queue_slots == 3);
  CHECK(stats.roots == 1 && stats.sinks == 1 && stats.levels == 3);
  CHECK(stats.max_level_width == 1 && stats.execution_edges == 2);
  CHECK(stats.declared_edges == 1 && stats.inferred_edges == 1);
  CHECK(stats.distinct_allocations == 2 && stats.distinct_bytes == 128);
  CHECK(stats.read_bytes == 64 && stats.written_bytes == 128);
  aigpuNode n;
  OK(aigpuGraphPlanRoot(plan, 0, &n));
  expect_node(n, 0);
  OK(aigpuGraphPlanSink(plan, 0, &n));
  expect_node(n, 2);
  OK(aigpuGraphPlanNode(plan, 1, &n));
  expect_node(n, 1);
  OK(aigpuGraphPlanPredecessor(plan, 2, 0, &n));
  expect_node(n, 1);
  OK(aigpuGraphPlanInferred(plan, 1, 0, &n));
  expect_node(n, 0);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuGraphPlanInferred(plan, 0, 0, &n));
  aigpuNodeInfo info;
  OK(aigpuGraphPlanInfo(plan, 1, &info));
  CHECK(info.node_index == 1 && info.level == 1 && info.critical);
  CHECK(info.inferred == 1 && info.predecessors == 1 && info.staging_bytes == 128);
  CHECK(!strcmp(info.kind, "copy") && !strcmp(info.label, "copy"));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuGraphPlanInfo(plan, 3, &info));
  size_t length;
  OK(aigpuGraphPlanDot(plan, NULL, 0, &length));
  char* text = malloc(length);
  CHECK(text);
  OK(aigpuGraphPlanDot(plan, text, length, &length));
  CHECK(strstr(text, "n0 -> n1 [style=dashed]") && strstr(text, "n1 -> n2"));
  free(text);
}

static void check_run(aigpuGraphRun run, aigpuNode copy, uint64_t version) {
  uint64_t generation;
  OK(aigpuGraphRunGeneration(run, &generation));
  CHECK(generation == version);
  aigpuTicket ready;
  OK(aigpuGraphRunCompletion(run, &ready));
  complete(ready);
  size_t accepted;
  OK(aigpuGraphRunCancel(run, &accepted));
  CHECK(accepted == 0);
  OK(aigpuGraphRunTicket(run, copy, &ready));
  uint64_t job;
  OK(aigpuTicketId(ready, &job));
  complete(ready);
  aigpuGraphProfile profile;
  OK(aigpuGraphRunProfile(run, &profile));
  DROP(run);
  aigpuGraphTiming timing;
  OK(aigpuGraphProfileTiming(profile, &timing));
  CHECK(timing.generation == version && timing.nodes == 3 && timing.total.commands == 3);
  CHECK(timing.critical_nodes <= 3 && timing.critical_work_ns == timing.total.work_ns);
  for (size_t i = 0; i < timing.critical_nodes; ++i) {
    size_t index;
    OK(aigpuGraphProfileCritical(profile, i, &index));
    CHECK(index == i);
  }
  aigpuNodeTiming node;
  OK(aigpuGraphProfileNode(profile, 1, &node));
  CHECK(node.node_index == 1 && node.profile.job == job && node.slack_ns == 0);
  CHECK(node.duration_ns == node.profile.finish_ns - node.profile.start_ns);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuGraphProfileNode(profile, 3, &node));
  DROP(profile);
}

struct change {
  aigpuGraphExec executable;
  aigpuPatch patch;
  aigpuResult status;
  uint64_t generation;
};

static void* update(void* data) {
  struct change* change = data;
  change->status = aigpuGraphExecUpdate(change->executable, 1, 1, &change->patch, &change->generation);
  return NULL;
}

static void graphs(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuBuffer a = allocate(ctx, 64);
  aigpuBuffer b = allocate(ctx, 64);
  aigpuGraph graph;
  OK(aigpuGraphCreate(&graph));
  aigpuCommand fill, copy, marker;
  uint8_t value = 19;
  OK(aigpuCommandFill(a, &value, 1, &fill));
  OK(aigpuCommandCopy(b, a, &copy));
  OK(aigpuCommandMarker("end", &marker));
  aigpuNode first, second, last;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuGraphAdd(graph, fill, 0, NULL, NULL));
  OK(aigpuGraphAdd(graph, fill, 0, NULL, &first));
  OK(aigpuGraphAdd(graph, copy, 0, NULL, &second));
  OK(aigpuGraphAdd(graph, marker, 1, &second, &last));
  size_t count;
  OK(aigpuGraphSize(graph, &count));
  CHECK(count == 3);
  OK(aigpuGraphPredecessors(graph, last, &count));
  CHECK(count == 1);
  aigpuNode parent;
  OK(aigpuGraphPredecessor(graph, last, 0, &parent));
  expect_node(parent, 1);
  aigpuCommand duplicate;
  OK(aigpuGraphGetCommand(graph, second, &duplicate));
  DROP(duplicate);
  aigpuGraphExec executable;
  OK(aigpuGraphConnect(graph, last, second));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuGraphInstantiate(graph, NULL, &executable));
  OK(aigpuGraphDisconnect(graph, last, second));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuGraphInstantiate(graph, NULL, &executable));
  aigpuGraphOptions options;
  OK(aigpuGraphOptionsInit(&options));
  CHECK(options.struct_size == sizeof(options) && options.reduce_transitive);
  options.infer_hazards = 2;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuGraphInstantiate(graph, &options, &executable));
  options.infer_hazards = 1;
  OK(aigpuGraphInstantiate(graph, &options, &executable));
  DROP(graph);
  DROP(fill);
  DROP(copy);
  DROP(marker);
  aigpuGraphPlan plan;
  OK(aigpuGraphExecPlan(executable, &plan));
  aigpuGraphExec forked;
  OK(aigpuGraphExecFork(executable, &forked));
  uint64_t generation;
  OK(aigpuGraphExecGeneration(executable, &generation));
  CHECK(generation == 1);
  aigpuGraphRun first_run;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuGraphLaunch(executable, lane, 0, NULL, NULL));
  OK(aigpuGraphLaunch(executable, lane, 0, NULL, &first_run));
  aigpuReadback original;
  OK(aigpuStreamDownload(lane, b, &original));
  struct change changes[2] = {0};
  pthread_t writers[2];
  for (size_t i = 0; i < 2; ++i) {
    value = (uint8_t)(i + 40);
    changes[i].executable = executable;
    changes[i].patch.node = first;
    OK(aigpuCommandFill(a, &value, 1, &changes[i].patch.command));
    CHECK(!pthread_create(&writers[i], NULL, update, &changes[i]));
  }
  for (size_t i = 0; i < 2; ++i) {
    CHECK(!pthread_join(writers[i], NULL));
    DROP(changes[i].patch.command);
  }
  size_t winner = changes[0].status == AIGPU_SUCCESS ? 0 : 1;
  CHECK(changes[winner].status == AIGPU_SUCCESS && changes[winner].generation == 2);
  CHECK(changes[1 - winner].status == AIGPU_BUSY && changes[1 - winner].generation == 0);
  OK(aigpuGraphExecGeneration(forked, &generation));
  CHECK(generation == 1);
  DROP(forked);
  aigpuGraphRun second_run;
  aigpuTicket predecessor;
  OK(aigpuReadbackTicket(original, &predecessor));
  OK(aigpuGraphLaunch(executable, lane, 1, &predecessor, &second_run));
  DROP(predecessor);
  DROP(executable);
  check_plan(plan);
  DROP(plan);
  check_run(first_run, second, 1);
  check_run(second_run, second, 2);
  uint8_t data[64];
  OK(aigpuReadbackCopy(original, data, 64, &count));
  for (size_t i = 0; i < 64; ++i) {
    CHECK(data[i] == 19);
  }
  DROP(original);
  readback(lane, b, data, 64);
  for (size_t i = 0; i < 64; ++i) {
    CHECK(data[i] == 40 + winner);
  }
  DROP(first);
  DROP(second);
  DROP(last);
  DROP(a);
  DROP(b);
  DROP(lane);
  DROP(ctx);
}

static void* wrong_thread(void* data) {
  EXPECT(AIGPU_BUSY, aigpuCaptureAbort(*(aigpuCapture*)data));
  return NULL;
}

static aigpuResult unreachable(void* data, const aigpuArgument* args, size_t count) {
  (void)data;
  (void)args;
  (void)count;
  abort();
}

static void reenter(void* data) {
  uint32_t value;
  EXPECT(AIGPU_BUSY, aigpuCaptureActive(*(aigpuCapture*)data, &value));
}

static void capture(void) {
  aigpuContext ctx = host();
  aigpuStream lanes[] = {stream(ctx), stream(ctx)};
  aigpuCapture capture;
  OK(aigpuCaptureBegin(lanes[0], &capture));
  pthread_t other;
  CHECK(!pthread_create(&other, NULL, wrong_thread, &capture));
  CHECK(!pthread_join(other, NULL));
  aigpuCommand marker;
  OK(aigpuCommandMarker("payload", &marker));
  aigpuNode a, b, c, d;
  OK(aigpuCaptureRecord(capture, lanes[0], &a));
  OK(aigpuCaptureWait(capture, lanes[1], a, &b));
  OK(aigpuCaptureSubmit(capture, lanes[1], marker, &c));
  aigpuGraph graph;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCaptureFinish(capture, &graph));
  OK(aigpuCaptureBarrier(capture, 2, lanes, &d));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCaptureFinish(capture, NULL));
  uint32_t active;
  OK(aigpuCaptureActive(capture, &active));
  CHECK(active);
  OK(aigpuCaptureFinish(capture, &graph));
  OK(aigpuCaptureActive(capture, &active));
  CHECK(!active);
  size_t size;
  OK(aigpuGraphSize(graph, &size));
  CHECK(size == 4);
  aigpuGraphExec executable;
  OK(aigpuGraphInstantiate(graph, NULL, &executable));
  aigpuGraphRun result;
  OK(aigpuGraphLaunch(executable, lanes[0], 0, NULL, &result));
  aigpuTicket ticket;
  OK(aigpuGraphRunCompletion(result, &ticket));
  complete(ticket);
  DROP(result);
  DROP(executable);
  DROP(graph);
  DROP(capture);
  DROP(marker);
  DROP(a);
  DROP(b);
  DROP(c);
  DROP(d);

  OK(aigpuCaptureBegin(lanes[0], &capture));
  aigpuCallback callback;
  OK(aigpuCallbackCreate(unreachable, &capture, reenter, &callback));
  OK(aigpuCommandHost("reentrant release", 0, NULL, callback, &marker));
  OK(aigpuCaptureSubmit(capture, lanes[0], marker, &a));
  DROP(callback);
  DROP(marker);
  DROP(a);
  OK(aigpuCaptureAbort(capture));
  DROP(capture);
  DROP(lanes[0]);
  DROP(lanes[1]);
  DROP(ctx);
}

int main(void) {
  graphs();
  capture();
  puts("runtime_b2 C API graphs: PASS");
  return 0;
}

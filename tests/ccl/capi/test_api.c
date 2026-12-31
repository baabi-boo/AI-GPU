// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl.h>
#include <math.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static atomic_uint checks;

static void check(int ok, int line, const char* expression) {
  atomic_fetch_add(&checks, 1);
  if (!ok) {
    fprintf(stderr, "failed at %d: %s (%s)\n", line, expression, aigpuCclLastError());
    abort();
  }
}

#define CHECK(expr) check((expr), __LINE__, #expr)
#define OK(expr) CHECK((expr) == AIGPU_CCL_OK)

static const aigpuCclProfile fast = {AIGPU_CCL_D2D, 10, 100000};
static const aigpuCclProfile slow = {AIGPU_CCL_PCIE, 200, 16000};

static void test_scalar(void) {
  CHECK(aigpuCclVersion() == AIGPU_CCL_API_VERSION);
  for (uint32_t i = 0; i <= AIGPU_CCL_NO_MEMORY; ++i) {
    CHECK(strcmp(aigpuCclStatusName(i), "unknown") != 0);
  }
  CHECK(!strcmp(aigpuCclStatusName(UINT32_MAX), "unknown"));
  CHECK(aigpuCclRetain(0) == AIGPU_CCL_INVALID_HANDLE);
  CHECK(aigpuCclLastError()[0] != 0);
  CHECK(aigpuCclRelease(UINT64_MAX) == AIGPU_CCL_INVALID_HANDLE);
  CHECK(aigpuCclDefaultOptions(NULL) == AIGPU_CCL_INVALID_ARGUMENT);
  OK(aigpuCclEncode(AIGPU_CCL_I8, AIGPU_CCL_SATURATE, NULL, 0, NULL, 0));
  CHECK(!*aigpuCclLastError());
  OK(aigpuCclDecode(AIGPU_CCL_BF16, NULL, 0, NULL, 0));
  float values[] = {-129, -127.5f, 1.5f, 2.5f, 128};
  int8_t data[5] = {0};
  int8_t expected[] = {-128, -128, 2, 2, 127};
  CHECK(aigpuCclEncode(AIGPU_CCL_I8, AIGPU_CCL_REJECT, values, 5, data, 5)
        == AIGPU_CCL_OVERFLOW);
  CHECK(!memcmp(data, (int8_t[5]){0}, 5));
  OK(aigpuCclEncode(AIGPU_CCL_I8, AIGPU_CCL_SATURATE, values, 5, data, 5));
  CHECK(!memcmp(data, expected, 5));
  CHECK(aigpuCclDecode(AIGPU_CCL_I8, data, 4, values, 5) == AIGPU_CCL_INVALID_SHAPE);
  OK(aigpuCclDecode(AIGPU_CCL_I8, data, 5, values, 5));
  for (int i = 0; i < 5; ++i) {
    CHECK(values[i] == expected[i]);
  }
  CHECK(aigpuCclDecode(990, data, 5, values, 5) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclDecode(AIGPU_CCL_F32, data, 5, values, SIZE_MAX) == AIGPU_CCL_OVERFLOW);
  uint8_t nan[] = {0x01, 0x7e};
  CHECK(aigpuCclDecode(AIGPU_CCL_F16, nan, 2, values, 1) == AIGPU_CCL_NON_FINITE);
  CHECK(values[0] == -128);
  values[0] = NAN;
  CHECK(aigpuCclEncode(AIGPU_CCL_I8, 0, values, 1, data, 1) == AIGPU_CCL_NON_FINITE);
  CHECK(data[0] == -128);
}

static void test_groups(void) {
  uint32_t counts[] = {2, 3};
  aigpuCclTopology parent;
  OK(aigpuCclCreateGrouped(counts, 2, &fast, &slow, &parent));
  aigpuCclTopologyInfo info;
  OK(aigpuCclGetTopology(parent, &info));
  CHECK(info.ranks == 5 && info.links == 20 && info.groups == 2);
  aigpuCclTopology child = 0;
  uint32_t duplicate[] = {3, 4, 3};
  CHECK(aigpuCclSubset(parent, duplicate, 3, &child) == AIGPU_CCL_INVALID_RANK);
  CHECK(!child);
  OK(aigpuCclSubset(parent, (uint32_t[]){3, 0, 4}, 3, &child));
  OK(aigpuCclRelease(parent));
  CHECK(aigpuCclGetTopology(parent, &info) == AIGPU_CCL_INVALID_HANDLE);
  OK(aigpuCclGetTopology(child, &info));
  CHECK(info.ranks == 3 && info.links == 6 && info.groups == 2);
  aigpuCclLink link;
  OK(aigpuCclGetLink(child, 1, &link));
  CHECK(link.source == 0 && link.destination == 2 && link.profile.fabric == fast.fabric);
  aigpuCclEndpoint endpoint;
  OK(aigpuCclGetEndpoint(child, 0, &endpoint));
  CHECK(endpoint.device == 1 && endpoint.die == 1 && !endpoint.host && !endpoint.partition);
  uint32_t rank = 11;
  OK(aigpuCclGetRank(child, &endpoint, &rank));
  CHECK(rank == 0);
  endpoint.partition = UINT32_MAX;
  CHECK(aigpuCclGetRank(child, &endpoint, &rank) == AIGPU_CCL_INVALID_RANK);
  CHECK(aigpuCclGetLink(child, info.links, &link) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclGetEndpoint(child, 3, &endpoint) == AIGPU_CCL_INVALID_RANK);
  OK(aigpuCclRelease(child));
}

static aigpuCclTopology cycle(void) {
  aigpuCclEndpoint endpoints[3] = {{0, 1, 0, 0}, {0, 1, 1, 0}, {1, 0, 0, 2}};
  aigpuCclLink links[3] = {{2, 0, slow, 33, 2}, {0, 1, fast, 17, 0}, {1, 2, slow, 42, 2}};
  aigpuCclTopology graph = 0;
  CHECK(aigpuCclCreateTopology(endpoints, 3, links, 2, &graph) == AIGPU_CCL_DISCONNECTED);
  CHECK(aigpuCclCreateTopology(endpoints, 3, links, SIZE_MAX, &graph) == AIGPU_CCL_RESOURCE_LIMIT);
  CHECK(aigpuCclCreateTopology(NULL, 3, links, 3, &graph) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(!graph);
  OK(aigpuCclCreateTopology(endpoints, 3, links, 3, &graph));
  aigpuCclLink link;
  OK(aigpuCclGetLink(graph, 2, &link));
  CHECK(link.source == 2 && link.destination == 0 && link.port == 33 && link.contention == 2);
  aigpuCclTopology subset = 0;
  CHECK(aigpuCclSubset(graph, (uint32_t[]){0, 1}, 2, &subset) == AIGPU_CCL_DISCONNECTED);
  CHECK(!subset);
  return graph;
}

static void test_invalid_config(void) {
  aigpuCclTopology graph = cycle();
  aigpuCclOptions options;
  OK(aigpuCclDefaultOptions(&options));
  CHECK(options.struct_size == sizeof(options) && !options.reserved);
  aigpuCclPlan plan = 0;
  aigpuCclRequest args = {.struct_size = sizeof(args), .dimensions = 2, .shape = {8, 8}};
  CHECK(aigpuCclCompile(graph, NULL, NULL, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclCompile(graph, &args, NULL, NULL) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclGetPlan(graph, &(aigpuCclPlanInfo){0}) == AIGPU_CCL_INVALID_HANDLE);
  options.struct_size--;
  CHECK(aigpuCclCompile(graph, &args, &options, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  options.struct_size++;
  options.reserved = 1;
  CHECK(aigpuCclCompile(graph, &args, &options, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  options.reserved = 0;
  options.total_bytes = 1;
  CHECK(aigpuCclCompile(graph, &args, &options, &plan) == AIGPU_CCL_RESOURCE_LIMIT);
  CHECK(strstr(aigpuCclLastError(), "no feasible collective plan") != NULL);
  args.shape[2] = 2;
  CHECK(aigpuCclCompile(graph, &args, NULL, &plan) == AIGPU_CCL_INVALID_SHAPE);
  args.shape[2] = 0;
  args.operation = AIGPU_CCL_ALL_GATHER;
  args.axis = 1;
  args.length_count = 2;
  CHECK(aigpuCclCompile(graph, &args, NULL, &plan) == AIGPU_CCL_INVALID_SHAPE);
  args.length_count = 3;
  CHECK(aigpuCclCompile(graph, &args, NULL, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  args.lengths = (size_t[]){3, 0, 5};
  args.struct_size++;
  CHECK(aigpuCclCompile(graph, &args, NULL, &plan) == AIGPU_CCL_INVALID_ARGUMENT);
  args.struct_size--;
  CHECK(!plan);
  OK(aigpuCclCompile(graph, &args, NULL, &plan));
  OK(aigpuCclRelease(graph));
  aigpuCclRankInfo part;
  OK(aigpuCclGetRankInfo(plan, 1, &part));
  CHECK(part.input.dimensions == 2 && !part.input.shape[1] && !part.input.bytes);
  CHECK(part.output.shape[1] == 8 && part.output.bytes == 256 && part.output.row_stride == 32);
  CHECK(part.output.regions == 2 && !part.output.contiguous);
  OK(aigpuCclRelease(plan));
  CHECK(aigpuCclRelease(plan) == AIGPU_CCL_INVALID_HANDLE);
}

enum { RANKS = 3, COUNT = 35, PACKET = 80 };
typedef int8_t Samples[COUNT];

static aigpuCclPlan make_plan(int reject, uint32_t algorithm) {
  aigpuCclTopology graph = cycle();
  aigpuCclOptions options;
  OK(aigpuCclDefaultOptions(&options));
  options.algorithm = algorithm;
  options.packet_bytes = PACKET;
  aigpuCclRequest request = {.struct_size = sizeof(request), .type = AIGPU_CCL_I8,
                             .dimensions = 2, .shape = {5, 7}, .overflow = (uint32_t)reject};
  aigpuCclPlan plan;
  OK(aigpuCclCompile(graph, &request, &options, &plan));
  OK(aigpuCclRelease(graph));
  OK(aigpuCclVerify(plan));
  return plan;
}

static size_t inspect(aigpuCclPlan plan) {
  aigpuCclPlanInfo info;
  OK(aigpuCclGetPlan(plan, &info));
  CHECK(info.ranks == RANKS && info.links == 3 && info.type == AIGPU_CCL_I8);
  CHECK(info.candidates == 4 && info.operation == AIGPU_CCL_ALL_REDUCE);
  aigpuCclRoute route;
  OK(aigpuCclGetRoute(plan, 0, 2, &route));
  CHECK(route.hops == 2 && route.links[0] == 0 && route.links[1] == 1);
  CHECK(route.latency_ns == fast.latency_ns + slow.latency_ns);
  CHECK(route.bottleneck_bytes_per_us == slow.bytes_per_us);
  const aigpuCclEstimate estimate = info.estimate;
  for (size_t i = 0; i < info.candidates; ++i) {
    aigpuCclCandidate item;
    OK(aigpuCclGetCandidate(plan, i, &item));
    CHECK(item.feasible && !item.rejection[0]);
    CHECK(item.estimate.estimated_ns >= estimate.estimated_ns);
  }
  size_t events = 0;
  uint64_t sent = 0;
  uint64_t elapsed = 0;
  for (size_t i = 0; i < estimate.rounds; ++i) {
    aigpuCclRound round;
    OK(aigpuCclGetRound(plan, i, &round));
    CHECK(round.first == events && round.count != 0);
    events += round.count;
    sent += round.payload_bytes;
    elapsed += round.estimated_ns;
  }
  CHECK(events == estimate.transfers && sent == estimate.payload_bytes);
  CHECK(elapsed == estimate.estimated_ns);
  uint64_t routed = 0;
  for (size_t i = 0; i < info.links; ++i) {
    aigpuCclLinkStats stats;
    OK(aigpuCclGetLinkStats(plan, i, &stats));
    routed += stats.bytes;
  }
  CHECK(routed == estimate.routed_bytes && routed >= sent);
  CHECK(aigpuCclGetRound(plan, estimate.rounds, &(aigpuCclRound){0}) == AIGPU_CCL_INVALID_ARGUMENT);
  return events;
}

static void test_drive(void) {
  aigpuCclPlan plan = make_plan(0, AIGPU_CCL_AUTOMATIC);
  const size_t events = inspect(plan);
  aigpuCclParticipant workers[RANKS];
  Samples data;
  for (uint32_t rank = 0; rank < RANKS; ++rank) {
    for (int i = 0; i < COUNT; ++i) {
      data[i] = (int8_t)(i + 4 * (int)rank);
    }
    data[0] = 80;
    OK(aigpuCclBegin(plan, rank, data, COUNT, &workers[rank]));
  }
  memset(data, 0, sizeof(data));
  for (size_t index = 0; index < events; ++index) {
    aigpuCclTransfer transfer;
    OK(aigpuCclGetTransfer(plan, index, &transfer));
    aigpuCclParticipant sender = workers[transfer.source];
    aigpuCclParticipant receiver = workers[transfer.destination];
    aigpuCclStep send;
    aigpuCclStep recv;
    OK(aigpuCclNext(sender, &send));
    OK(aigpuCclNext(receiver, &recv));
    CHECK(send.direction == AIGPU_CCL_SEND && send.peer == transfer.destination);
    CHECK(recv.direction == AIGPU_CCL_RECEIVE && recv.peer == transfer.source);
    CHECK(send.event == index && recv.event == index && send.bytes == recv.bytes);
    aigpuCclSegment segment;
    OK(aigpuCclGetSegment(plan, transfer.segment, &segment));
    CHECK(send.bytes <= PACKET && send.bytes == segment.wire_bytes);
    CHECK(send.bytes == segment.elements * 16);
    CHECK(segment.source == AIGPU_CCL_EVERY_RANK);
    uint8_t packet[PACKET];
    CHECK(aigpuCclFinish(receiver, data, COUNT, NULL) == AIGPU_CCL_INVALID_ORDER);
    CHECK(aigpuCclSend(receiver, index, packet, send.bytes) == AIGPU_CCL_INVALID_ORDER);
    CHECK(aigpuCclSend(sender, index, packet, send.bytes - 1) == AIGPU_CCL_INVALID_SHAPE);
    CHECK(aigpuCclSend(sender, index + 1, packet, send.bytes) == AIGPU_CCL_INVALID_ORDER);
    OK(aigpuCclSend(sender, index, packet, send.bytes));
    CHECK(aigpuCclReceive(receiver, index, NULL, recv.bytes) == AIGPU_CCL_INVALID_ARGUMENT);
    CHECK(aigpuCclReceive(receiver, index, packet, recv.bytes + 1) == AIGPU_CCL_INVALID_SHAPE);
    OK(aigpuCclReceive(receiver, index, packet, recv.bytes));
  }
  OK(aigpuCclRelease(plan));
  for (uint32_t rank = 0; rank < RANKS; ++rank) {
    aigpuCclStep finish;
    OK(aigpuCclNext(workers[rank], &finish));
    CHECK(finish.direction == AIGPU_CCL_FINISH && finish.bytes == COUNT);
    CHECK(finish.event == SIZE_MAX && finish.peer == AIGPU_CCL_EVERY_RANK);
    size_t saturated;
    CHECK(aigpuCclFinish(workers[rank], &saturated, COUNT, &saturated) == AIGPU_CCL_INVALID_ARGUMENT);
    CHECK(aigpuCclFinish(workers[rank], NULL, COUNT, &saturated) == AIGPU_CCL_INVALID_ARGUMENT);
    OK(aigpuCclFinish(workers[rank], data, COUNT, &saturated));
    CHECK(saturated == 1 && data[0] == 127);
    for (int i = 1; i < COUNT; ++i) {
      CHECK(data[i] == 3*i + 12);
    }
    CHECK(aigpuCclNext(workers[rank], &finish) == AIGPU_CCL_INVALID_ORDER);
    OK(aigpuCclRelease(workers[rank]));
  }
}

static void test_abort(void) {
  aigpuCclPlan plan = make_plan(1, AIGPU_CCL_RING);
  aigpuCclTransfer transfer;
  OK(aigpuCclGetTransfer(plan, 0, &transfer));
  Samples data = {0};
  aigpuCclParticipant cursor;
  OK(aigpuCclBegin(plan, transfer.destination, data, COUNT, &cursor));
  aigpuCclStep item;
  OK(aigpuCclNext(cursor, &item));
  uint8_t bad[PACKET];
  memset(bad, 255, sizeof(bad));
  CHECK(aigpuCclReceive(cursor, 0, bad, item.bytes) == AIGPU_CCL_CORRUPT_MESSAGE);
  CHECK(aigpuCclNext(cursor, &item) == AIGPU_CCL_ABORTED);
  CHECK(aigpuCclFinish(cursor, data, COUNT, NULL) == AIGPU_CCL_ABORTED);
  OK(aigpuCclRelease(cursor));

  Samples input[RANKS];
  Samples output[RANKS] = {{0}};
  memset(input, 100, sizeof(input));
  aigpuCclBinding bindings[RANKS];
  for (unsigned i = 0; i < RANKS; ++i) {
    bindings[i] = (aigpuCclBinding){input[i], COUNT, output[i], COUNT};
  }
  aigpuCclStatistics stats = {.payload_bytes = 979};
  CHECK(aigpuCclExecute(plan, bindings, RANKS, &stats) == AIGPU_CCL_OVERFLOW);
  CHECK(aigpuCclExecute(plan, bindings, 0, &stats) == AIGPU_CCL_INVALID_SHAPE);
  bindings[1].output = output[0] + 1;
  CHECK(aigpuCclExecute(plan, bindings, RANKS, &stats) == AIGPU_CCL_INVALID_ARGUMENT);
  bindings[1].output = &stats;
  CHECK(aigpuCclExecute(plan, bindings, RANKS, &stats) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(stats.payload_bytes == 979 && !stats.transfers);
  CHECK(!memcmp(output, (Samples[RANKS]){{0}}, sizeof(output)));
  OK(aigpuCclRelease(plan));
}

static void test_exchange(void) {
  aigpuCclTopology graph;
  OK(aigpuCclCreateUniform(2, &slow, &graph));
  aigpuCclPlan plan;
  size_t lengths[] = {1, 2, 1, 0};
  aigpuCclRequest request = {.struct_size = sizeof(request), .type = AIGPU_CCL_I8,
                             .operation = AIGPU_CCL_ALL_TO_ALL,
                             .dimensions = 2, .shape = {2, 0}, .axis = 1,
                             .lengths = lengths, .length_count = 4};
  OK(aigpuCclCompile(graph, &request, NULL, &plan));
  memset(lengths, 0, sizeof(lengths));
  int8_t data[] = {1, 2, 3, 4, 5, 6, 7, 8};
  const int8_t expected[] = {1, 7, 4, 8, 2, 3, 5, 6};
  aigpuCclBinding bindings[] = {{data, 6, data, 4}, {data + 6, 2, data + 4, 4}};
  OK(aigpuCclExecute(plan, bindings, 2, NULL));
  CHECK(!memcmp(data, expected, sizeof(expected)));
  OK(aigpuCclRelease(plan));
  OK(aigpuCclRelease(graph));
}

static void* run(void* argument) {
  aigpuCclPlan shared = *(aigpuCclPlan*)argument;
  CHECK(!*aigpuCclLastError());
  for (int trial = 0; trial < 80; ++trial) {
    OK(aigpuCclRetain(shared));
    Samples data[RANKS];
    aigpuCclBinding bindings[RANKS];
    for (unsigned rank = 0; rank < RANKS; ++rank) {
      memset(data[rank], trial - 40 + (int)rank, COUNT);
      bindings[rank] = (aigpuCclBinding){data[rank], COUNT, data[rank], COUNT};
    }
    aigpuCclStatistics stats;
    OK(aigpuCclExecute(shared, bindings, RANKS, &stats));
    CHECK(!stats.saturated_elements && stats.combined_elements == (RANKS - 1) * COUNT);
    CHECK(stats.transfers > 0 && stats.payload_bytes > 0);
    for (unsigned rank = 0; rank < RANKS; ++rank) {
      for (size_t i = 0; i < COUNT; ++i) {
        CHECK(data[rank][i] == 3 * (trial - 39));
      }
    }
    OK(aigpuCclRelease(shared));
  }
  OK(aigpuCclRelease(shared));
  return NULL;
}

static void test_threads(void) {
  aigpuCclPlan shared = make_plan(0, AIGPU_CCL_DOUBLE_TREE);
  enum { THREADS = 8 };
  pthread_t threads[THREADS];
  for (int i = 0; i < THREADS; ++i) {
    OK(aigpuCclRetain(shared));
    CHECK(pthread_create(threads + i, NULL, run, &shared) == 0);
  }
  OK(aigpuCclRelease(shared));
  CHECK(aigpuCclRetain(0) == AIGPU_CCL_INVALID_HANDLE);
  for (int i = 0; i < THREADS; ++i) {
    CHECK(pthread_join(threads[i], NULL) == 0);
  }
  CHECK(strstr(aigpuCclLastError(), "unknown") != NULL);
  CHECK(aigpuCclRetain(shared) == AIGPU_CCL_INVALID_HANDLE);
}

int main(void) {
  test_scalar();
  test_groups();
  test_invalid_config();
  test_drive();
  test_abort();
  test_exchange();
  test_threads();
  printf("CCL C API: %u checks passed\n", atomic_load(&checks));
  return 0;
}

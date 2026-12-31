// SPDX-License-Identifier: Apache-2.0
#define _POSIX_C_SOURCE 200809L
#include <aigpu/ccl_transport.h>

#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static atomic_uint checks;

#define CHECK(condition) do { \
  if (!(condition)) { \
    fprintf(stderr, "%s:%d failed %s (%s)\n", __FILE__, __LINE__, #condition, aigpuCclLastError()); \
    abort(); \
  } \
  atomic_fetch_add_explicit(&checks, 1, memory_order_relaxed); \
} while (0)
#define OK(expression) CHECK((expression) == AIGPU_CCL_OK)

static aigpuCclProgram prepare(unsigned ranks, size_t elements) {
  aigpuCclTopology topology;
  const aigpuCclProfile profile = {AIGPU_CCL_LOCAL, 10, 1000};
  OK(aigpuCclCreateUniform(ranks, &profile, &topology));
  const aigpuCclRequest request = {
    .struct_size = sizeof(aigpuCclRequest),
    .operation = AIGPU_CCL_ALL_REDUCE,
    .type = AIGPU_CCL_F32,
    .dimensions = 1,
    .shape = {elements}
  };
  aigpuCclOptions options;
  OK(aigpuCclDefaultOptions(&options));
  options.algorithm = AIGPU_CCL_RING;
  options.packet_bytes = 8192;
  aigpuCclPlan plan;
  OK(aigpuCclCompile(topology, &request, &options, &plan));
  OK(aigpuCclRelease(topology));
  aigpuCclProgram program = 0;
  CHECK(aigpuCclPrepare(plan, 1, &program) == AIGPU_CCL_RESOURCE_LIMIT);
  CHECK(program == 0);
  OK(aigpuCclPrepare(plan, 0, &program));
  OK(aigpuCclRelease(plan));
  aigpuCclProgramInfo info;
  OK(aigpuCclGetProgram(program, &info));
  CHECK(info.size == ranks && info.agreement_bytes > 0 && info.largest_packet <= 8192);
  CHECK(aigpuCclVerify(program) == AIGPU_CCL_INVALID_HANDLE);
  return program;
}

static void defaults(void) {
  CHECK(aigpuCclTransportVersion() == 1 && aigpuCclVersion() == 1);
  aigpuCclCall call;
  OK(aigpuCclDefaultCall(&call));
  CHECK(call.tag == 0 && call.timeout_ms == 30000);
  aigpuCclLimits limits;
  OK(aigpuCclDefaultLimits(&limits));
  CHECK(limits.struct_size == sizeof(limits) && limits.metadata_bytes == 65536);
  CHECK(limits.packet_bytes == (16u << 20));
  aigpuCclWorld world = 0;
  CHECK(aigpuCclOpenLocal(0, 1, 0, 0, &world) == AIGPU_CCL_INVALID_RANK);
  CHECK(aigpuCclOpenLocal(2, 0, 0, 0, &world) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclOpenLocal(1, 1, 0, 0, 0) == AIGPU_CCL_INVALID_ARGUMENT);
  --limits.struct_size;
  CHECK(aigpuCclOpenLocal(2, 1, &limits, 0, &world) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(world == 0);
  ++limits.struct_size;
  limits.packet_bytes = 0;
  CHECK(aigpuCclOpenLocal(2, 1, &limits, 0, &world) == AIGPU_CCL_INVALID_ARGUMENT);
  OK(aigpuCclOpenLocal(1, 1, 0, 0, &world));
  aigpuCclComm comm;
  CHECK(aigpuCclLocalRank(world, 1, &comm) == AIGPU_CCL_INVALID_RANK);
  CHECK(aigpuCclBarrier(world, 0, 0) == AIGPU_CCL_INVALID_HANDLE);
  OK(aigpuCclLocalRank(world, 0, &comm));
  OK(aigpuCclRelease(world));
  call.timeout_ms = UINT64_MAX;
  CHECK(aigpuCclBarrier(comm, &call, 0) == AIGPU_CCL_INVALID_ARGUMENT);
  aigpuCclProgram program = prepare(1, 0);
  aigpuCclBinding empty = {0};
  aigpuCclOutcome outcome;
  OK(aigpuCclExecuteRank(comm, program, &empty, 0, &outcome));
  CHECK(outcome.report.sequence == 1 && outcome.global.payload_bytes == 0);
  OK(aigpuCclRelease(program));
  OK(aigpuCclRelease(comm));
  CHECK(aigpuCclAbort(comm) == AIGPU_CCL_INVALID_HANDLE);
}

enum { RANKS = 3, ELEMENTS = 13001 };

struct worker {
  unsigned rank;
  aigpuCclComm comm;
  aigpuCclProgram program;
};

static void directory(unsigned rank, aigpuCclComm comm) {
  const unsigned char record[] = {2, 0, 7};
  aigpuCclRecords records;
  OK(aigpuCclGatherRecords(comm, record, rank, 0, &records));
  aigpuCclDirectory directory;
  OK(aigpuCclGetDirectory(records, &directory));
  CHECK(directory.size == RANKS && directory.report.sequence == 2);
  unsigned char output[3] = {99, 99, 99};
  CHECK(aigpuCclReadRecord(records, RANKS, output, 1) == AIGPU_CCL_INVALID_RANK);
  CHECK(aigpuCclReadRecord(records, 0, output, 1) == AIGPU_CCL_INVALID_SHAPE);
  CHECK(output[0] == 99);
  for (unsigned i = 0; i < RANKS; ++i) {
    CHECK(directory.lengths[i] == i);
    OK(aigpuCclReadRecord(records, i, i ? output : NULL, i));
    CHECK(!memcmp(output, record, i));
  }
  OK(aigpuCclRelease(records));
  size_t result[RANKS * RANKS];
  aigpuCclReport report;
  CHECK(aigpuCclLengths(comm, rank, 0, result, 0, &report) == AIGPU_CCL_INVALID_SHAPE);
  OK(aigpuCclLengths(comm, rank * 3, 0, result, RANKS, &report));
  CHECK(report.sequence == 3);
  for (unsigned i = 0; i < RANKS; ++i) {
    CHECK(result[i] == i * 3);
    result[i] = rank * RANKS + i;
  }
  CHECK(aigpuCclCounts(comm, result, RANKS, 0, result, RANKS, 0) == AIGPU_CCL_INVALID_SHAPE);
  OK(aigpuCclCounts(comm, result, RANKS, 0, result, RANKS * RANKS, &report));
  CHECK(report.sequence == 4);
  for (unsigned i = 0; i < RANKS * RANKS; ++i) {
    CHECK(result[i] == i);
  }
}

static void* member(void* context) {
  struct worker* worker = context;
  const unsigned rank = worker->rank;
  aigpuCclComm comm = worker->comm;
  aigpuCclCommInfo info;
  OK(aigpuCclGetComm(comm, &info));
  CHECK(info.rank == rank && info.size == RANKS && info.epoch == 37);
  CHECK(info.limits.metadata_bytes == 65536);
  const aigpuCclCall call = {123, 30000};
  aigpuCclReport report;
  OK(aigpuCclBarrier(comm, &call, &report));
  CHECK(report.tag == 123 && report.epoch == 37 && report.sequence == 1);
  CHECK(report.traffic.sent_frames > 0 && report.traffic.received_bytes > 0);
  directory(rank, comm);

  uint32_t color = 0;
  aigpuCclSubgroup group;
  OK(aigpuCclSplit(comm, 87, rank == 1 ? 0 : &color, RANKS - rank, &call, &group));
  CHECK(group.report.sequence == 5);
  if (rank == 1) {
    CHECK(!group.size && !group.child);
  } else {
    CHECK(group.size == 2 && group.members[0] == 2 && group.members[1] == 0);
    OK(aigpuCclGetComm(group.child, &info));
    CHECK(info.rank == (rank == 0) && info.size == 2 && info.epoch == 87);
    OK(aigpuCclBarrier(group.child, 0, NULL));
    OK(aigpuCclRelease(group.child));
  }

  float* data = malloc(ELEMENTS * sizeof(float));
  CHECK(data != NULL);
  aigpuCclBinding input = {data, ELEMENTS * sizeof(float), data, ELEMENTS * sizeof(float)};
  CHECK(aigpuCclExecuteRank(comm, worker->program, &input, 0, (aigpuCclOutcome*)data)
        == AIGPU_CCL_INVALID_ARGUMENT);
  --input.output_bytes;
  CHECK(aigpuCclExecuteRank(comm, worker->program, &input, 0, NULL) == AIGPU_CCL_INVALID_SHAPE);
  ++input.output_bytes;
  for (unsigned run = 0; run < 2; ++run) {
    for (unsigned i = 0; i < ELEMENTS; ++i) {
      data[i] = (float)(rank + run + i % 100);
    }
    aigpuCclOutcome result;
    OK(aigpuCclExecuteRank(comm, worker->program, &input, &call, &result));
    CHECK(result.report.sequence == run + 6 && result.report.tag == 123);
    CHECK(result.local_saturated == 0 && result.global.saturated_elements == 0);
    CHECK(result.global.combined_elements == 2 * ELEMENTS);
    CHECK(result.report.traffic.received_payload > 0 && result.report.traffic.sent_payload > 0);
    for (unsigned i = 0; i < ELEMENTS; ++i) {
      CHECK(data[i] == (float)(3 * (run + 1 + i % 100)));
    }
  }
  free(data);
  aigpuCclProgress progress;
  OK(aigpuCclGetProgress(comm, &progress));
  CHECK(progress.completed == 7 && !progress.active && !progress.aborted);
  OK(aigpuCclRelease(comm));
  OK(aigpuCclRelease(worker->program));
  return NULL;
}

static void threaded(void) {
  struct worker workers[RANKS];
  pthread_t threads[RANKS];
  aigpuCclWorld world;
  OK(aigpuCclOpenLocal(RANKS, 37, NULL, 1024, &world));
  aigpuCclProgram program = prepare(RANKS, ELEMENTS);
  for (unsigned rank = 0; rank < RANKS; ++rank) {
    workers[rank].rank = rank;
    workers[rank].program = program;
    OK(aigpuCclRetain(program));
    OK(aigpuCclLocalRank(world, rank, &workers[rank].comm));
  }
  OK(aigpuCclRelease(world));
  OK(aigpuCclRelease(program));
  for (unsigned i = 0; i < RANKS; ++i) {
    CHECK(!pthread_create(&threads[i], NULL, member, &workers[i]));
  }
  for (unsigned i = 0; i < RANKS; ++i) {
    CHECK(!pthread_join(threads[i], NULL));
  }
}

static void* waiting(void* context) {
  aigpuCclComm comm = *(aigpuCclComm*)context;
  CHECK(aigpuCclBarrier(comm, NULL, NULL) == AIGPU_CCL_ABORTED);
  OK(aigpuCclRelease(comm));
  return NULL;
}

static void interrupts(void) {
  int pair[2];
  CHECK(!socketpair(AF_UNIX, SOCK_STREAM, 0, pair));
  const int left[] = {-1, pair[0]};
  const int right[] = {pair[1], -1};
  aigpuCclComm a, b;
  OK(aigpuCclAttach(0, left, 2, 88, NULL, &a));
  OK(aigpuCclAttach(1, right, 2, 88, NULL, &b));
  CHECK(!close(pair[0]) && !close(pair[1]));
  pthread_t thread;
  OK(aigpuCclRetain(a));
  CHECK(!pthread_create(&thread, NULL, waiting, &a));
  aigpuCclProgress state = {0};
  while (aigpuCclGetProgress(a, &state) == AIGPU_CCL_OK && !state.active) {
    sched_yield();
  }
  CHECK(state.active);
  CHECK(aigpuCclBarrier(a, NULL, NULL) == AIGPU_CCL_INVALID_ORDER);
  OK(aigpuCclAbort(a));
  CHECK(!pthread_join(thread, NULL));
  CHECK(aigpuCclBarrier(b, NULL, NULL) == AIGPU_CCL_TRANSPORT_ERROR);
  OK(aigpuCclGetProgress(b, &state));
  CHECK(state.aborted && !state.active && !state.completed);
  OK(aigpuCclRelease(a));
  OK(aigpuCclRelease(b));
}

static void child(const char* argument) {
  aigpuCclComm comm;
  OK(aigpuCclJoin(argument, NULL, &comm));
  aigpuCclCommInfo info;
  OK(aigpuCclGetComm(comm, &info));
  CHECK(info.size == 2 && info.epoch == 560);
  aigpuCclProgram program = prepare(2, 1);
  float value = 9 + info.rank;
  const aigpuCclBinding bindings = {&value, 4, &value, 4};
  OK(aigpuCclExecuteRank(comm, program, &bindings, NULL, NULL));
  CHECK(value == 19);
  OK(aigpuCclRelease(comm));
  OK(aigpuCclRelease(program));
}

static void jobs(void) {
  const char* arguments[] = {"--worker"};
  aigpuCclWorker worker = {"/proc/self/exe", arguments, 1, NULL};
  aigpuCclWorker workers[2] = {worker, worker};
  aigpuCclJob job;
  aigpuCclJobReport report;
  worker.argument_count = AIGPU_CCL_MAX_WORKER_ARGS + 1;
  CHECK(aigpuCclLaunch(1, &worker, 1, 0, &job) == AIGPU_CCL_RESOURCE_LIMIT);
  worker.argument_count = 1;
  worker.directory = "";
  CHECK(aigpuCclLaunch(1, &worker, 1, 0, &job) == AIGPU_CCL_INVALID_ARGUMENT);
  worker.directory = NULL;
  worker.executable = "./test";
  CHECK(aigpuCclLaunch(1, &worker, 1, 0, &job) == AIGPU_CCL_INVALID_ARGUMENT);
  CHECK(aigpuCclJoin("invalid", NULL, &job) == AIGPU_CCL_INVALID_ARGUMENT);
  OK(aigpuCclLaunch(560, workers, 2, 0, &job));
  CHECK(aigpuCclWaitJob(job, UINT64_MAX, 1, &report) == AIGPU_CCL_INVALID_ARGUMENT);
  OK(aigpuCclWaitJob(job, 30000, 1000, &report));
  CHECK(report.reason == AIGPU_CCL_COMPLETE && report.size == 2 && report.elapsed_ns > 0);
  for (unsigned i = 0; i < 2; ++i) {
    CHECK(report.workers[i].rank == i && report.workers[i].pid > 0);
    CHECK(report.workers[i].code == 0 && report.workers[i].signal_number == 0);
  }
  OK(aigpuCclRelease(job));
  arguments[0] = "--hold";
  OK(aigpuCclLaunch(561, workers, 2, 0, &job));
  OK(aigpuCclCancelJob(job));
  OK(aigpuCclWaitJob(job, 30000, 0, &report));
  CHECK(report.reason == AIGPU_CCL_CANCELLED);
  OK(aigpuCclRelease(job));
}

int main(int argc, char** argv) {
  if (argc == 3 && !strcmp(argv[1], "--worker")) {
    child(argv[2]);
    return 0;
  }
  if (argc == 3 && !strcmp(argv[1], "--hold")) {
    pause();
    return 1;
  }
  CHECK(argc == 1);
  defaults();
  threaded();
  interrupts();
  jobs();
  printf("aigpuCCL distributed C17: %u checks PASS\n", atomic_load(&checks));
  return 0;
}

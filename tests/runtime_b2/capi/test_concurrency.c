// SPDX-License-Identifier: Apache-2.0
#include "check.h"

#include <pthread.h>
#include <stdatomic.h>

struct gate {
  pthread_mutex_t lock;
  pthread_cond_t change;
  int entered;
  int opened;
  atomic_uint destroyed;
  aigpuContext ctx;
  aigpuStream lane;
  aigpuTicket self;
};

static aigpuResult blocking(void* data, const aigpuArgument* args, size_t count) {
  CHECK(!args && !count);
  struct gate* gate = data;
  CHECK(!pthread_mutex_lock(&gate->lock));
  gate->entered = 1;
  CHECK(!pthread_cond_broadcast(&gate->change));
  while (!gate->opened) {
    CHECK(!pthread_cond_wait(&gate->change, &gate->lock));
  }
  CHECK(!pthread_mutex_unlock(&gate->lock));
  EXPECT(AIGPU_WOULD_DEADLOCK, aigpuContextClose(gate->ctx));
  EXPECT(AIGPU_WOULD_DEADLOCK, aigpuTicketWait(gate->self, 0, NULL));
  EXPECT(AIGPU_WOULD_DEADLOCK, aigpuStreamSynchronize(gate->lane, AIGPU_WAIT_FOREVER, NULL));
  return AIGPU_SUCCESS;
}

static void finish_callback(void* data) {
  struct gate* gate = data;
  aigpuStreamInfo info;
  OK(aigpuStreamGetInfo(gate->lane, &info));
  DROP(gate->lane);
  atomic_fetch_add(&gate->destroyed, 1);
}

static void worker_lifetime(void) {
  struct gate gate = {.lock = PTHREAD_MUTEX_INITIALIZER, .change = PTHREAD_COND_INITIALIZER};
  aigpuContextOptions options;
  OK(aigpuContextOptionsInit(&options));
  options.workers = 1;
  options.queue_capacity = 2;
  OK(aigpuContextCreateHost(&options, &gate.ctx));
  gate.lane = stream(gate.ctx);
  OK(aigpuRetain(gate.lane));
  aigpuCallback callback;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCallbackCreate(NULL, &gate, finish_callback, &callback));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCallbackCreate(blocking, &gate, finish_callback, NULL));
  CHECK(!atomic_load(&gate.destroyed));
  OK(aigpuCallbackCreate(blocking, &gate, finish_callback, &callback));
  aigpuCommand command;
  OK(aigpuCommandHost("blocking", 0, NULL, callback, &command));
  DROP(callback);
  gate.self = submit(gate.lane, command);
  CHECK(!pthread_mutex_lock(&gate.lock));
  while (!gate.entered) {
    CHECK(!pthread_cond_wait(&gate.change, &gate.lock));
  }
  CHECK(!pthread_mutex_unlock(&gate.lock));
  CHECK(!atomic_load(&gate.destroyed));
  aigpuCompletion status;
  EXPECT(AIGPU_PENDING, aigpuStreamQuery(gate.lane, &status));
  CHECK(status.status == AIGPU_PENDING);
  EXPECT(AIGPU_TIMEOUT, aigpuTicketWait(gate.self, 1, &status));
  CHECK(status.status == AIGPU_TIMEOUT);
  EXPECT(AIGPU_TIMEOUT, aigpuContextSynchronize(gate.ctx, 0, &status));
  EXPECT(AIGPU_PENDING, aigpuTicketQuery(gate.self, &status));
  uint32_t accepted;
  OK(aigpuTicketCancel(gate.self, &accepted));
  CHECK(!accepted);
  OK(aigpuCommandMarker("cancel me", &command));
  aigpuTicket pending;
  OK(aigpuStreamSubmit(gate.lane, command, 1, &gate.self, &pending));
  EXPECT(AIGPU_BUSY, aigpuStreamReset(gate.lane));
  aigpuTicket untouched = 101;
  EXPECT(AIGPU_QUEUE_FULL, aigpuStreamSubmit(gate.lane, command, 0, NULL, &untouched));
  CHECK(untouched == 101);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuTicketCancel(pending, NULL));
  OK(aigpuTicketCancel(pending, &accepted));
  CHECK(accepted);
  OK(aigpuTicketCancel(pending, &accepted));
  CHECK(!accepted);
  EXPECT(AIGPU_PENDING, aigpuTicketQuery(pending, NULL));
  CHECK(!pthread_mutex_lock(&gate.lock));
  gate.opened = 1;
  CHECK(!pthread_cond_broadcast(&gate.change));
  CHECK(!pthread_mutex_unlock(&gate.lock));
  EXPECT(AIGPU_CANCELLED, aigpuTicketWait(pending, AIGPU_WAIT_FOREVER, &status));
  CHECK(status.cause == AIGPU_CANCELLED && status.origin > 0);
  CHECK(atomic_load(&gate.destroyed) == 1);
  complete(gate.self);
  EXPECT(AIGPU_CANCELLED, aigpuStreamSynchronize(gate.lane, 0, NULL));
  OK(aigpuStreamReset(gate.lane));
  run(gate.lane, command);
  DROP(pending);
  DROP(gate.lane);
  DROP(gate.ctx);
  CHECK(!pthread_cond_destroy(&gate.change));
  CHECK(!pthread_mutex_destroy(&gate.lock));
}

static aigpuResult reject(void* data, const aigpuArgument* args, size_t count) {
  CHECK(count == 2 && args[0].mode == AIGPU_READ && args[1].mode == AIGPU_WRITE);
  CHECK(args[0].input && !args[0].output && !args[1].input && args[1].output);
  CHECK(args[0].bytes == 32 && args[1].bytes == 32);
  memcpy(args[1].output, args[0].input, 32);
  return *(aigpuResult*)data;
}

static void rollback(void) {
  aigpuContext ctx = host();
  aigpuStream one = stream(ctx);
  aigpuStream two = stream(ctx);
  aigpuBuffer a = allocate(ctx, 32);
  aigpuBuffer b = allocate(ctx, 32);
  aigpuTicket ticket;
  OK(aigpuStreamFill(one, a, 21, &ticket));
  complete(ticket);
  OK(aigpuStreamFill(one, b, 44, &ticket));
  complete(ticket);
  aigpuResult rc = AIGPU_IO_ERROR;
  aigpuCallback callback;
  OK(aigpuCallbackCreate(reject, &rc, NULL, &callback));
  aigpuUse args[] = {{a, AIGPU_READ}, {b, AIGPU_WRITE}};
  aigpuCommand command;
  args[0].mode = 256;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandHost("bad", 2, args, callback, &command));
  args[0].mode = AIGPU_READ;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandHost("bad", 2, NULL, callback, &command));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuCommandHost("bad", SIZE_MAX, args, callback, &command));
  OK(aigpuCommandHost("rollback", 2, args, callback, &command));
  DROP(callback);
  const aigpuResult codes[] = {AIGPU_IO_ERROR, AIGPU_PENDING, AIGPU_WOULD_DEADLOCK,
                               AIGPU_CANCELLED, AIGPU_DEPENDENCY_FAILED, AIGPU_TIMEOUT,
                               UINT32_MAX};
  for (size_t i = 0; i < COUNT(codes); ++i) {
    rc = codes[i];
    const aigpuResult expected = i == 0 ? rc : AIGPU_CALLBACK_FAILED;
    OK(aigpuStreamSubmit(one, command, 0, NULL, &ticket));
    aigpuTicket dependent;
    OK(aigpuStreamWait(two, ticket, &dependent));
    aigpuCompletion detail;
    EXPECT(AIGPU_DEPENDENCY_FAILED, aigpuTicketWait(dependent, AIGPU_WAIT_FOREVER, &detail));
    uint64_t id;
    OK(aigpuTicketId(ticket, &id));
    CHECK(detail.origin == id && detail.cause == expected);
    EXPECT(expected, aigpuTicketQuery(ticket, NULL));
    size_t size;
    char message[256];
    OK(aigpuTicketMessage(ticket, message, sizeof(message), &size));
    CHECK(strstr(message, "host function") && size == strlen(message) + 1);
    DROP(dependent);
    DROP(ticket);
    OK(aigpuStreamReset(one));
    OK(aigpuStreamReset(two));
    uint8_t values[32];
    readback(two, b, values, sizeof(values));
    for (size_t j = 0; j < COUNT(values); ++j) {
      CHECK(values[j] == 44);
    }
  }
  rc = AIGPU_SUCCESS;
  run(one, command);
  uint8_t values[32];
  readback(two, b, values, sizeof(values));
  CHECK(values[0] == 21 && values[31] == 21);
  aigpuContext other = host();
  aigpuStream wrong = stream(other);
  EXPECT(AIGPU_WRONG_CONTEXT, aigpuStreamFill(wrong, b, 99, &ticket));
  DROP(wrong);
  DROP(other);
  DROP(a);
  DROP(b);
  DROP(one);
  DROP(two);
  DROP(ctx);
}

enum { THREADS = 6, PASSES = 240 };

static aigpuResult increment(void* unused, const aigpuArgument* args, size_t count) {
  CHECK(!unused && count == 1 && args[0].mode == AIGPU_READ_WRITE);
  CHECK(args[0].bytes == sizeof(uint32_t) && args[0].input == args[0].output);
  uint32_t value;
  memcpy(&value, args[0].input, sizeof(value));
  ++value;
  memcpy(args[0].output, &value, sizeof(value));
  return AIGPU_SUCCESS;
}

struct worker {
  aigpuStream lane;
  aigpuCommand command;
};

static void* producer(void* context) {
  struct worker* state = context;
  for (unsigned i = 0; i < PASSES; ++i) {
    OK(aigpuRetain(state->command));
    aigpuTicket ticket;
    OK(aigpuStreamSubmit(state->lane, state->command, 0, NULL, &ticket));
    DROP(state->command);
    complete(ticket);
    EXPECT(AIGPU_INVALID_HANDLE, aigpuRelease(ticket));
    CHECK(*aigpuLastError());
  }
  DROP(state->command);
  DROP(state->lane);
  return NULL;
}

static void shared_command(void) {
  aigpuContext ctx = host();
  aigpuBuffer counter = allocate(ctx, sizeof(uint32_t));
  aigpuStream control = stream(ctx);
  uint32_t value = 0;
  upload(control, counter, &value, sizeof(value));
  const aigpuUse use = {counter, AIGPU_READ_WRITE};
  aigpuCommand command;
  aigpuCallback callback;
  OK(aigpuCallbackCreate(increment, NULL, NULL, &callback));
  OK(aigpuCommandHost("add one", 1, &use, callback, &command));
  DROP(callback);
  pthread_t threads[THREADS];
  struct worker workers[THREADS];
  for (size_t i = 0; i < THREADS; ++i) {
    OK(aigpuRetain(command));
    workers[i] = (struct worker){stream(ctx), command};
    CHECK(!pthread_create(&threads[i], NULL, producer, &workers[i]));
  }
  DROP(command);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextId(ctx, NULL));
  for (size_t i = 0; i < THREADS; ++i) {
    CHECK(!pthread_join(threads[i], NULL));
  }
  CHECK(strstr(aigpuLastError(), "output pointer"));
  readback(control, counter, &value, sizeof(value));
  CHECK(value == THREADS * PASSES);
  aigpuQueueStats stats;
  OK(aigpuContextQueueStats(ctx, &stats));
  CHECK(stats.succeeded == THREADS * PASSES + 2 && !stats.failed);
  DROP(control);
  DROP(counter);
  DROP(ctx);
}

int main(void) {
  worker_lifetime();
  rollback();
  shared_command();
  puts("runtime_b2 C API concurrency: PASS");
  return 0;
}

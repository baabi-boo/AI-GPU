// SPDX-License-Identifier: Apache-2.0
#include "queue_fixture.h"

#include <pthread.h>
#include <sched.h>
#include <time.h>

static struct ag_executor_stats exited(struct ag_mock_executor *worker, int result) {
  struct ag_executor_stats stats;
  struct timespec begin, now;

  CHECK(!clock_gettime(CLOCK_MONOTONIC, &begin));
  do {
    if (ag_mock_executor_stats(worker, &stats) || clock_gettime(CLOCK_MONOTONIC, &now)) {
      abort();
    }
    if (stats.exited) {
      break;
    }
    sched_yield();
  } while (now.tv_sec < begin.tv_sec + 5);
  CHECK(stats.exited && stats.result == result);
  CHECK(!ag_mock_executor_stop(worker, &stats));
  CHECK(stats.exited && stats.result == result);
  return stats;
}

static void dormant(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_mock_executor *executor, *other = NULL;
  struct ag_executor_stats stats;
  struct ag_batch batch = {0};
  struct ag_ticket ticket;
  struct ag_event_batch events;
  __u64 queue = new_queue(arena, 0, 4);

  map_all(arena, SYSTEM, PAGE);
  CHECK(!ag_batch_wait(&batch, BASE, 11, DRM_AIGPU_COMPARE_EQ));
  CHECK(!ag_batch_signal(&batch, BASE + 8, 77));
  ticket = post(arena, queue, &batch, 2, 0, 0);
  CHECK(!ag_events_read(&arena.endpoint, 0, &events));
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  CHECK(ag_mock_wait(arena.file, &ticket, 0) == -ETIMEDOUT);
  CHECK(ag_mock_executor_start(arena.file, 0, &other) == -EINVAL);
  CHECK(ag_mock_executor_start(arena.file, arena.context + 1, &other) == -ENOENT);
  CHECK(!ag_mock_executor_start(arena.file, arena.context, &executor));
  CHECK(ag_mock_executor_start(arena.file, arena.context, &other) == -EBUSY);
  CHECK(!other && ag_mock_close(arena.file) == -EBUSY);
  CHECK(ag_mock_wait(arena.file, &ticket, 2) == -ETIMEDOUT);
  CHECK(!info(arena, queue).attempts);
  CHECK(!ag_ring(&arena.endpoint, &ticket, 0));
  CHECK(!ag_mock_poll(arena.file, 5000));
  CHECK(!ag_events_read(&arena.endpoint, events.cursor, &events));
  CHECK(events.count == 1 && events.records[0].type == DRM_AIGPU_EVENT_QUEUE_BLOCKED);
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  CHECK(ag_mock_wait(arena.file, &ticket, 2) == -ETIMEDOUT);
  CHECK(info(arena, queue).blocked == DRM_AIGPU_WAIT_VALUE);
  CHECK(!ag_mock_executor_stats(executor, &stats));
  CHECK(stats.sleeps && stats.attempted && !stats.completed && !stats.exited);
  write_value(arena, BASE, 11);
  CHECK(!ag_mock_wait(arena.file, &ticket, 5000));
  CHECK(!ag_mock_wait(arena.file, &ticket, 0));
  CHECK(read_value(arena, BASE + 8) == 77);
  CHECK(!ag_mock_executor_stop(executor, &stats));
  CHECK(stats.completed == 2 && stats.exited && !stats.result);
  CHECK(stats.attempted == info(arena, queue).attempts);
  CHECK(!ag_mock_executor_start(arena.file, arena.context, &executor));
  ticket = post(arena, queue, &batch, 2, 2, 1);
  CHECK(!ag_mock_wait(arena.file, &ticket, 5000));
  CHECK(!ag_mock_executor_stop(executor, NULL));
  arena_close(arena);
}

struct blocked {
  struct ag_mock_file *file;
  struct ag_ticket ticket;
  int status;
};

static void *waiter(void *arg) {
  struct blocked *work = arg;

  work->status = ag_mock_wait(work->file, &work->ticket, 5000);
  return NULL;
}

static void lifecycle(void) {
  unsigned int scenario;

  for (scenario = 0; scenario < 5; ++scenario) {
    struct arena arena = arena_open(PAGE, PAGE);
    struct ag_mock_executor *worker;
    struct ag_batch batch = {0};
    __u64 queue = new_queue(arena, 0, 4);
    struct blocked work = { .file = arena.file };
    struct ag_event_batch events;
    pthread_t thread;
    int expected[] = {-EIO, -ENOENT, -ENODEV, -ECANCELED, -ESTALE};

    map_all(arena, LOCAL, PAGE);
    CHECK(!ag_events_read(&arena.endpoint, 0, &events));
    CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
    CHECK(!ag_batch_wait(&batch, BASE, 3, DRM_AIGPU_COMPARE_GE));
    work.ticket = post(arena, queue, &batch, 2, 0, 1);
    CHECK(!ag_mock_executor_start(arena.file, arena.context, &worker));
    CHECK(!ag_mock_poll(arena.file, 5000));
    CHECK(!pthread_create(&thread, NULL, waiter, &work));
    switch (scenario) {
    case 0:
      reset(arena);
      break;
    case 1:
      CHECK(!ag_release(&arena.endpoint, arena.context));
      break;
    case 2:
      CHECK(!ag_mock_unplug(arena.device));
      break;
    case 3:
      CHECK(!ag_queue_abort(&arena.endpoint, arena.context, queue));
      break;
    case 4: {
      __u64 revision = 2;

      CHECK(!apply(arena, &revision, unmap(BASE, PAGE)));
      break;
    }
    }
    CHECK(!pthread_join(thread, NULL));
    CHECK(work.status == expected[scenario]);
    CHECK(ag_mock_close(arena.file) == -EBUSY);
    if (scenario < 3) {
      CHECK(!exited(worker, expected[scenario]).completed);
    } else {
      struct ag_executor_stats stats;

      CHECK(!ag_mock_executor_stop(worker, &stats));
      CHECK(!stats.result && !stats.completed && stats.exited);
    }
    CHECK(!ag_mock_audit(arena.device));
    CHECK(!ag_mock_close(arena.file));
    CHECK(!ag_mock_destroy(arena.device));
  }
}

static void managed_replay(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_mock_executor *worker;
  struct ag_batch batch = {0};
  struct ag_ticket ticket;
  struct drm_aigpu_fault fault;
  struct ag_event_batch events;
  __u64 queue = new_queue(arena, 0, 4);

  map_all(arena, MANAGED, PAGE);
  CHECK(!ag_events_read(&arena.endpoint, 0, &events));
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  CHECK(!ag_mock_executor_start(arena.file, arena.context, &worker));
  CHECK(!ag_batch_signal(&batch, BASE, 0xfedcba9812345678ULL));
  ticket = post(arena, queue, &batch, 2, 0, 1);
  CHECK(!ag_mock_poll(arena.file, 5000));
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(fault.ticket == info(arena, queue).fault_ticket && fault.address == BASE);
  CHECK(!ag_resolve(&arena.endpoint, &fault, LOCAL));
  CHECK(!ag_mock_wait(arena.file, &ticket, 5000));
  CHECK(read_value(arena, BASE) == 0xfedcba9812345678ULL);
  CHECK(!ag_mock_executor_stop(worker, NULL));
  arena_close(arena);
}

static void independent(void) {
  struct arena a = arena_open(PAGE, PAGE);
  struct arena b = a;
  struct drm_aigpu_context context = create(1, 0, 2);
  struct ag_mock_executor *left, *right;
  struct ag_executor_stats stats;
  struct ag_batch batch = {0};
  struct ag_ticket x, y;
  __u64 q, p;

  CHECK(!CALL(a.file, CONTEXT, context));
  b.context = context.handle;
  map_all(a, LOCAL, PAGE);
  map_all(b, SYSTEM, PAGE);
  q = new_queue(a, 0, 4);
  p = new_queue(b, 1, 4);
  CHECK(!ag_mock_executor_start(a.file, a.context, &left));
  CHECK(!ag_mock_executor_start(b.file, b.context, &right));
  CHECK(!ag_batch_wait(&batch, BASE, 9, DRM_AIGPU_COMPARE_EQ));
  CHECK(!ag_batch_signal(&batch, BASE + 8, 104));
  x = post(a, q, &batch, 2, 0, 1);
  y = post(b, p, &batch, 2, 0, 1);
  write_value(b, BASE, 9);
  CHECK(!ag_mock_wait(a.file, &y, 5000));
  CHECK(ag_mock_wait(b.file, &x, 1) == -ETIMEDOUT);
  CHECK(!read_value(a, BASE + 8) && read_value(b, BASE + 8) == 104);
  CHECK(!ag_mock_executor_stop(left, &stats));
  CHECK(!stats.completed && !stats.result);
  CHECK(ag_mock_close(a.file) == -EBUSY);
  CHECK(!ag_mock_executor_stop(right, &stats));
  CHECK(stats.completed == 2 && !stats.result);
  CHECK(!ag_release(&a.endpoint, b.context));
  arena_close(a);
}

struct producer {
  const struct ag_endpoint *endpoint;
  const struct ag_batch *batch;
  struct ag_submission submission;
  struct ag_ticket ticket;
  int rc;
};

static void *race(void *argument) {
  struct producer *p = argument;

  p->rc = ag_submit_batch(p->endpoint, &p->submission, p->batch, &p->ticket);
  return NULL;
}

static void order(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_mock_executor *worker;
  struct ag_executor_stats stats;
  struct ag_batch batch = {0};
  struct ag_ticket first = {0};
  __u64 q = new_queue(arena, 0, 4);
  __u32 i;

  map_all(arena, LOCAL, PAGE);
  CHECK(!ag_mock_executor_start(arena.file, arena.context, &worker));
  CHECK(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_DMA));
  for (i = 0; i < 128; ++i) {
    struct producer jobs[4] = {0};
    pthread_t threads[4];
    unsigned int j, won = 0;

    for (j = 0; j < 4; ++j) {
      jobs[j].endpoint = &arena.endpoint;
      jobs[j].batch = &batch;
      jobs[j].submission = (struct ag_submission){arena.context, q, 2, i, 11 + j, 1};
      CHECK(!pthread_create(&threads[j], NULL, race, &jobs[j]));
    }
    for (j = 0; j < 4; ++j) {
      CHECK(!pthread_join(threads[j], NULL));
      if (!jobs[j].rc) {
        CHECK(!ag_mock_wait(arena.file, &jobs[j].ticket, 5000));
        CHECK(jobs[j].ticket.sequence == i + 1);
        CHECK(inspect(arena, jobs[j].ticket).cookie == 11 + j);
        ++won;
        if (i == 0) {
          first = jobs[j].ticket;
        }
      } else {
        CHECK(jobs[j].rc == -ESTALE);
      }
    }
    CHECK(won == 1 && !ag_mock_wait(arena.file, &first, 0));
  }
  CHECK(!ag_mock_executor_stop(worker, &stats));
  CHECK(stats.completed == 128 && stats.attempted == stats.completed);
  arena_close(arena);
}

static void cancellation(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_batch batch = {0};
  __u64 q = new_queue(arena, 0, 4);
  struct blocked blocked = { .file = arena.file };
  pthread_t thread;
  void *result;

  CHECK(!ag_batch_fence(&batch, DRM_AIGPU_FENCE_GPU));
  blocked.ticket = post(arena, q, &batch, 1, 0, 0);
  CHECK(!pthread_create(&thread, NULL, waiter, &blocked));
  CHECK(!pthread_cancel(thread));
  CHECK(!pthread_join(thread, &result) && result == PTHREAD_CANCELED);
  CHECK(!ag_ring(&arena.endpoint, &blocked.ticket, 0));
  CHECK(!ag_drive(&arena.endpoint, &blocked.ticket, 1, NULL));
  arena_close(arena);
}

int main(void) {
  dormant();
  lifecycle();
  managed_replay();
  independent();
  order();
  cancellation();
  return pass("asynchronous issue, admission races and teardown");
}

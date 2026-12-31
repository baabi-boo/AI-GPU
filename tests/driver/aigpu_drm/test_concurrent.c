// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

#include <pthread.h>

#define THREADS 8U
#define ROUNDS 128U

struct race {
  struct ag_endpoint endpoint;
  struct ag_mock_file *file;
  pthread_barrier_t *barrier;
  struct drm_aigpu_context context;
  int rc;
};

static void *reserve(void *opaque) {
  struct race *entry = opaque;
  struct ag_placement request = {
    .local_bytes = 4096,
    .queue_count = 1,
    .slice = AG_ANY_SLICE,
  };
  unsigned int round;

  for (round = 0; round < ROUNDS; ++round) {
    request.minimum_queues = round % 2 == 0 ? 1 : 0;
    pthread_barrier_wait(entry->barrier);
    entry->rc = ag_acquire(&entry->endpoint, &request, &entry->context);
    pthread_barrier_wait(entry->barrier);
    pthread_barrier_wait(entry->barrier);
    if (!entry->rc) {
      entry->rc = ag_release(&entry->endpoint, entry->context.handle);
    } else if (entry->rc == -ENOSPC) {
      entry->rc = 0;
    }
    pthread_barrier_wait(entry->barrier);
  }
  return NULL;
}

static void reservations(void) {
  struct ag_mock_device *device = probe();
  struct race entries[THREADS];
  pthread_t threads[THREADS];
  pthread_barrier_t barrier;
  unsigned int i, round;

  CHECK(!pthread_barrier_init(&barrier, NULL, THREADS + 1));
  for (i = 0; i < THREADS; ++i) {
    entries[i].barrier = &barrier;
    entries[i].file = client(device, 100 + i, 0);
    entries[i].endpoint = bind_client(entries[i].file);
    CHECK(!pthread_create(&threads[i], NULL, reserve, &entries[i]));
  }
  for (round = 0; round < ROUNDS; ++round) {
    __u64 used = 0;
    unsigned int successes = 0;

    pthread_barrier_wait(&barrier);
    pthread_barrier_wait(&barrier);
    for (i = 0; i < THREADS; ++i) {
      if (entries[i].rc) {
        CHECK(round % 2 == 0 && entries[i].rc == -ENOSPC);
        continue;
      }
      CHECK(!(entries[i].context.reservation.queues & used));
      used |= entries[i].context.reservation.queues;
      ++successes;
    }
    if (round % 2 == 0) {
      CHECK(successes == 1 && used == 1);
    } else {
      CHECK(successes == THREADS && used == (1U << THREADS) - 1);
    }
    CHECK(!ag_mock_audit(device));
    pthread_barrier_wait(&barrier);
    pthread_barrier_wait(&barrier);
    for (i = 0; i < THREADS; ++i) {
      CHECK(!entries[i].rc);
    }
    CHECK(!ag_mock_audit(device));
  }
  for (i = 0; i < THREADS; ++i) {
    CHECK(!pthread_join(threads[i], NULL));
    CHECK(!ag_mock_close(entries[i].file));
  }
  CHECK(!pthread_barrier_destroy(&barrier));
  CHECK(!ag_mock_destroy(device));
}

static void *wait_event(void *opaque) {
  struct race *entry = opaque;

  pthread_barrier_wait(entry->barrier);
  entry->rc = ag_mock_poll(entry->file, 30000);
  return NULL;
}

static void waiters(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 0, 1);
  struct ag_endpoint endpoint = bind_client(file);
  struct race entries[THREADS];
  pthread_t threads[THREADS];
  pthread_barrier_t barrier;
  unsigned int i, round;

  CHECK(!pthread_barrier_init(&barrier, NULL, THREADS + 1));
  for (round = 0; round < 2; ++round) {
    for (i = 0; i < THREADS; ++i) {
      entries[i].barrier = &barrier;
      entries[i].file = file;
      CHECK(!pthread_create(&threads[i], NULL, wait_event, &entries[i]));
    }
    pthread_barrier_wait(&barrier);
    if (!round) {
      CHECK(!ag_mock_interrupt(device, 1));
    } else {
      CHECK(!ag_mock_unplug(device));
    }
    for (i = 0; i < THREADS; ++i) {
      CHECK(!pthread_join(threads[i], NULL));
      CHECK(entries[i].rc == (round ? -ENODEV : 0));
    }
    if (!round) {
      CHECK(!ag_events_ack(&endpoint, 1));
    }
  }
  CHECK(!pthread_barrier_destroy(&barrier));
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));
}

struct exchange {
  struct ag_mock_file *admin;
  struct ag_endpoint endpoint;
  unsigned int trigger;
  unsigned int changes;
  unsigned int queries;
};

static int swap_layout(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct exchange *entry = opaque;
  struct drm_aigpu_layout layout = divide(0, 1 + entry->changes);

  if (command == DRM_IOCTL_AIGPU_QUERY) {
    ++entry->queries;
  }
  if ((entry->trigger == 0 && command == DRM_IOCTL_AIGPU_SLICE && !entry->changes)
      || (entry->trigger == 1 && command == DRM_IOCTL_AIGPU_CONTEXT && !entry->changes)
      || (entry->trigger == 2 && command == DRM_IOCTL_AIGPU_QUERY && entry->queries == 2)
      || (entry->trigger == 3 && command == DRM_IOCTL_AIGPU_CONTEXT)
      || (entry->trigger == 4 && command == DRM_IOCTL_AIGPU_SLICE)) {
    CHECK(!CALL(entry->admin, LAYOUT, layout));
    ++entry->changes;
  }
  return entry->endpoint.request(entry->endpoint.opaque, command, payload, bytes);
}

static void reconfigure(void) {
  unsigned int trigger;

  for (trigger = 0; trigger < 6; ++trigger) {
    struct ag_mock_device *device = probe();
    struct ag_mock_file *user = client(device, 123, 0);
    struct ag_mock_file *admin = client(device, 0, 1);
    struct exchange exchange = { admin, bind_client(user), trigger == 5 ? 1 : trigger, 0, 0 };
    struct ag_endpoint transport = { &exchange, swap_layout };
    struct ag_placement request = { .queue_count = 1, .local_bytes = 4096, .slice = AG_ANY_SLICE };
    struct drm_aigpu_context result = {0};
    struct ag_snapshot snapshot;
    int rc;

    if (trigger == 5) {
      request.slice = 0;
      request.revision = 1;
    }
    rc = ag_acquire(&transport, &request, &result);
    if (trigger < 3) {
      CHECK(!rc && result.revision == 2 && exchange.changes == 1);
      CHECK(!ag_release(&transport, result.handle));
    } else if (trigger == 5) {
      CHECK(rc == -ESTALE && !result.handle && exchange.changes == 1);
    } else {
      CHECK(rc == -EAGAIN && !result.handle && exchange.changes == 8);
    }
    CHECK(!ag_mock_audit(device));
    CHECK(!ag_snapshot_read(&exchange.endpoint, &snapshot));
    CHECK(!snapshot.slices[0].contexts && snapshot.device.layout_revision == exchange.changes + 1);
    CHECK(!ag_mock_close(admin));
    CHECK(!ag_mock_close(user));
    CHECK(!ag_mock_destroy(device));
  }
}

int main(void) {
  reservations();
  waiters();
  reconfigure();
  return pass("parallel reservation, poll, removal and reconfiguration races");
}

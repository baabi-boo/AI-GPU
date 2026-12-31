// SPDX-License-Identifier: Apache-2.0
#define _POSIX_C_SOURCE 200809L
#include "fixture.h"

#include <pthread.h>
#include <stdatomic.h>

struct worker {
  aigpuDrmRegion region;
  aigpuDrmJournal journal;
  aigpuDrmImage image;
  uint64_t expected;
  pthread_barrier_t* gate;
  atomic_uint* won;
  atomic_uint* written;
};

static void meet(pthread_barrier_t* gate) {
  int result = pthread_barrier_wait(gate);
  CHECK(!result || result == PTHREAD_BARRIER_SERIAL_THREAD);
}

static void* run_worker(void* opaque) {
  struct worker* w = opaque;
  meet(w->gate);
  uint64_t number = 0;
  aigpuDrmRevision revision;
  aigpuResult rc = aigpuDrmJournalAppend(w->journal, w->image, &number, &revision);
  if (rc == AIGPU_SUCCESS) {
    CHECK(revision.number == 1 && !revision.dependency);
    atomic_fetch_add(w->won, 1);
  } else {
    CHECK(rc == AIGPU_BUSY);
  }
  uint8_t byte = 39;
  rc = aigpuDrmRegionFill(w->region, &byte, 1, w->expected);
  if (rc == AIGPU_SUCCESS) {
    atomic_fetch_add(w->written, 1);
  } else {
    CHECK(rc == AIGPU_BUSY);
  }
  const aigpuDrmFailure* failure = aigpuDrmLastFailure();
  meet(w->gate);
  CHECK(failure->driver_errno == (rc == AIGPU_SUCCESS ? 0 : -ESTALE));
  for (unsigned i = 0; i < 64; ++i) {
    aigpuDrmImage copy;
    OK(aigpuDrmJournalRead(w->journal, 0, &copy));
    uint8_t value;
    OK(aigpuDrmImageRead(copy, "view", 0, &value, 1));
    CHECK(!value);
    DROP(copy);
    OK(aigpuDrmRegionInspect(w->region, &value, 1, 0));
    CHECK(value == byte);
  }
  DROP(w->region);
  DROP(w->journal);
  DROP(w->image);
  return NULL;
}

static void contention(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion region = mapped(lease, 1, LOCAL);
  aigpuDrmBinding source = {"view", region, 0};
  aigpuDrmImage image;
  OK(aigpuDrmImageCreate(lease, 1, &source, NULL, &image));
  aigpuDrmJournal journal;
  OK(aigpuDrmJournalCreate(NULL, &journal));
  pthread_t workers[6];
  pthread_barrier_t gate;
  atomic_uint won = 0;
  atomic_uint written = 0;
  CHECK(!pthread_barrier_init(&gate, NULL, COUNT(workers)));
  struct worker job = {region, journal, image, info(region).object.version, &gate, &won, &written};
  for (size_t i = 0; i < COUNT(workers); ++i) {
    OK(aigpuRetain(job.region));
    OK(aigpuRetain(job.image));
    OK(aigpuRetain(job.journal));
    CHECK(!pthread_create(&workers[i], NULL, run_worker, &job));
  }
  DROP(lease);
  DROP(region);
  DROP(journal);
  DROP(image);
  for (size_t i = 0; i < COUNT(workers); ++i) {
    CHECK(!pthread_join(workers[i], NULL));
  }
  CHECK(!pthread_barrier_destroy(&gate));
  CHECK(won == 1 && written == 1);
  aigpuDrmView state;
  EXPECT(AIGPU_INVALID_HANDLE, aigpuDrmRegionInfo(region, &state));
}

static void prefixes(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion view = storage(lease, PAGE * 2, MANAGED);
  aigpuDrmRegion first = slice(view, 0, PAGE);
  OK(aigpuDrmRegionPrefetch(first, SYSTEM));
  uint8_t input[PAGE * 2];
  memset(input, 255, sizeof(input));
  BUSY(aigpuDrmRegionWrite(view, input, sizeof(input), 0));
  aigpuDrmFailure failure = *aigpuDrmLastFailure();
  CHECK(failure.completed == PAGE && failure.driver_errno == -EAGAIN);
  CHECK(failure.guard == info(view).object.version);
  expect_bytes(first, 255);
  struct drm_aigpu_fault fault;
  OK(aigpuDrmLeaseFault(lease, &fault));
  OK(aigpuDrmLeaseResolve(lease, &fault, SYSTEM));
  aigpuDrmRegion suffix = slice(view, failure.completed, PAGE);
  OK(aigpuDrmRegionWrite(suffix, input + failure.completed, PAGE, failure.guard));
  expect_bytes(view, 255);
  DROP(suffix);
  DROP(first);
  DROP(view);
  DROP(lease);
}

int main(void) {
  contention();
  prefixes();
  puts("runtime_b2 DRM C optimistic publication, version races and restartable prefixes: PASS");
  return 0;
}

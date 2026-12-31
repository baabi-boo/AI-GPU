// SPDX-License-Identifier: Apache-2.0
#include "service_fixture.h"

#include <pthread.h>

static void direct(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  struct ag_mock_file *other = client(arena.device, 100, 1);
  struct ag_endpoint *ep = &arena.endpoint;
  __u64 object = allocate(arena, MANAGED, PAGE);
  struct drm_aigpu_service request;
  struct drm_aigpu_query query;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service_policy choose = policy(PREVIEW);
  __u32 word = 7;

  INIT(query);
  CHECK(!CALL(arena.file, QUERY, query));
  CHECK(query.capabilities & DRM_AIGPU_CAP_SERVICE);
  INIT(request);
  request.context = arena.context;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.ticket = 1;
  CHECK(CALL(arena.file, SERVICE, request) == -ESTALE);
  CHECK(ag_fill(ep, arena.context, range(object, 0, 0), &word, 4, PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  CHECK(fault.ticket == 1);
  CHECK(CALL(other, SERVICE, request) == -ENOENT);
  CHECK(!ag_mock_close(other));
  request.policy.domain = MANAGED;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = policy(CLEAN);
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = choose;
  request.policy.oldest_through = 1;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = choose;
  request.policy.priority = 1;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = policy(EVICT);
  request.policy.priority = 8;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = choose;
  request.policy.reserved = 1;
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = policy(0x10);
  CHECK(CALL(arena.file, SERVICE, request) == -EINVAL);
  request.policy = choose;
  request.requests = request.displaced = UINT32_MAX;
  request.restored_bytes = request.free.eligible_local = 7;
  request.demand[31].access = READ;
  request.victims[31].range.object = 7;
  CHECK(!CALL(arena.file, SERVICE, request));
  CHECK(request.requests == 1 && request.demand[0].target == SYSTEM && !request.displaced);
  CHECK(!request.restored_bytes && !request.free.eligible_local);
  CHECK(!request.demand[31].access && !request.victims[31].range.object);
  CHECK(ag_service(ep, NULL, choose, &request) == -EINVAL);
  CHECK(ag_service(ep, &fault, choose, NULL) == -EINVAL);
  fault.domain = SYSTEM;
  CHECK(ag_service(ep, &fault, choose, &request) == -EINVAL);
  fault.domain = 0;
  fault.access = RW;
  CHECK(ag_service(ep, &fault, choose, &request) == -EINVAL);
  fault.access = WRITE;
  fault.address = BASE;
  CHECK(ag_service(ep, &fault, choose, &request) == -EINVAL);
  CHECK(pending(arena).ticket == 1);
  arena_close(arena);
}

struct proxy {
  struct ag_mock_file *file;
  unsigned damage;
};

static int intercept(void *opaque, unsigned command, void *payload, size_t size) {
  struct proxy *proxy = opaque;
  struct drm_aigpu_service *reply = payload;
  struct drm_aigpu_demand *a = &reply->demand[0];
  struct drm_aigpu_demand *b = &reply->demand[1];
  struct drm_aigpu_victim *v = &reply->victims[0];
  int rc = ag_mock_ioctl(proxy->file, command, payload, size);

  CHECK(command == DRM_IOCTL_AIGPU_SERVICE && !rc);
  CHECK(reply->requests == 2 && reply->displaced == 2 && reply->assigned_system == 2);
  switch (proxy->damage) {
  case 0:
    ++reply->context;
    break;
  case 1:
    ++reply->ticket;
    break;
  case 2:
    reply->policy.domain = LOCAL;
    break;
  case 3:
    reply->free.total_bytes = 1;
    break;
  case 4:
    reply->free.eligible_system = 1;
    break;
  case 5:
    reply->transfer_bytes = 1;
    break;
  case 6:
    reply->operation = DRM_AIGPU_TRANSFER_DOWNLOAD;
    break;
  case 7:
    ++reply->revision;
    break;
  case 8:
    reply->requests = 33;
    break;
  case 9:
    a->range.offset = b->range.offset;
    break;
  case 10:
    ++a->range.version;
    break;
  case 11:
    a->access = READ;
    break;
  case 12:
    b->target = LOCAL;
    break;
  case 13:
    b->before.domain = MANAGED;
    break;
  case 14:
    ++reply->restored_bytes;
    break;
  case 15:
    ++reply->reclaimed_bytes;
    break;
  case 16:
    ++reply->deviations;
    break;
  case 17:
    ++reply->assigned_local;
    break;
  case 18:
    reply->displaced = 33;
    break;
  case 19:
    reply->demand[2].range.object = 1;
    break;
  case 20:
    v->range.offset = b->range.offset;
    break;
  case 21:
    v->before.advice.flags = DRM_AIGPU_RETAIN;
    break;
  case 22:
    v->before.advice.priority = 7;
    break;
  case 23:
    v->encoded = PAGE - 4;
    reply->encoded_bytes = v->encoded + reply->victims[1].encoded;
    break;
  case 24:
    ++reply->encoded_bytes;
    break;
  case 25:
    reply->victims[1] = *v;
    break;
  case 26:
    ++reply->evicted_bytes;
    break;
  case 27:
    reply->victims[31].range.object = 1;
    break;
  case 28:
    v->before.domain = LOCAL;
    break;
  case 29:
    reply->free.total_bytes = 33 * PAGE;
    break;
  case 30:
    reply->transfer_bytes = UINT64_MAX;
    break;
  case 31: {
    struct drm_aigpu_demand first = *a;

    CHECK(reply->operation == DRM_AIGPU_TRANSFER_COPY && a->access == READ && b->access == WRITE);
    *a = *b;
    *b = first;
    break;
  }
  default:
    CHECK(0);
  }
  return 0;
}

static void replies(void) {
  struct arena arena = arena_open(PAGE, 2 * PAGE);
  struct proxy proxy = {arena.file, 0};
  struct ag_endpoint endpoint = { .request = intercept, .opaque = &proxy };
  struct drm_aigpu_service receipt = {0};
  struct drm_aigpu_fault fault;
  __u64 object = map_all(arena, MANAGED, 4 * PAGE);
  __u32 value = 1;

  resident(arena, object, 2, 2, SYSTEM);
  CHECK(ag_fill(&arena.endpoint, arena.context, range(0, BASE, 2), &value, sizeof(value),
                2 * PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  for (proxy.damage = 0; proxy.damage < 31; ++proxy.damage) {
    CHECK(ag_service(&endpoint, &fault, policy(EVICT | PREVIEW), &receipt) == -EPROTO);
    CHECK(!receipt.context && !receipt.requests && !receipt.displaced);
    CHECK(pending(arena).ticket == fault.ticket);
  }
  CHECK(!ag_cancel_fault(&arena.endpoint, &fault));
  CHECK(ag_copy(&arena.endpoint, arena.context, range(0, BASE, 2), range(0, BASE + PAGE, 2),
                PAGE, NULL) == -EAGAIN);
  fault = pending(arena);
  proxy.damage = 31;
  CHECK(ag_service(&endpoint, &fault, policy(EVICT | PREVIEW), &receipt) == -EPROTO);
  CHECK(!receipt.context && !receipt.requests && !receipt.displaced);
  CHECK(!ag_service(&arena.endpoint, &fault, policy(EVICT), &receipt));
  CHECK(receipt.requests == 2 && receipt.displaced == 2);
  no_fault(arena);
  arena_close(arena);
}

struct contestant {
  struct ag_endpoint *ep;
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service commit;
  int status;
};

static void *run_service(void *opaque) {
  struct contestant *work = opaque;

  work->status = ag_service(work->ep, &work->fault, policy(EVICT), &work->commit);
  return NULL;
}

static void replay(void) {
  struct arena arena = arena_open(PAGE, 3 * PAGE);
  __u64 queue = new_queue(arena, 0, 4);
  __u64 object = map_all(arena, MANAGED, 5 * PAGE);
  struct ag_batch batch = {0};
  struct ag_ticket ticket;
  struct ag_event_batch events;
  struct ag_mock_executor *worker;
  struct ag_executor_stats stats;
  struct contestant rivals[2] = {0};
  struct drm_aigpu_fault fault;
  struct drm_aigpu_service receipt;
  pthread_t threads[2];
  __u64 observed;
  unsigned i;

  resident(arena, object, 0, 1, SYSTEM);
  write_value(arena, BASE, 0xfedcba9876543210ULL);
  evict(arena, object, 0, 1);
  resident(arena, object, 2, 3, SYSTEM);
  CHECK(!ag_batch_managed_move(&batch, BASE + PAGE, BASE, PAGE));
  ticket = post(arena, queue, &batch, 2, 0, 1);
  CHECK(!ag_events_read(&arena.endpoint, 0, &events));
  CHECK(!ag_events_ack(&arena.endpoint, events.cursor));
  CHECK(!ag_mock_executor_start(arena.file, arena.context, &worker));
  CHECK(!ag_mock_poll(arena.file, 5000));
  fault = pending(arena);
  CHECK(!ag_service(&arena.endpoint, &fault, policy(EVICT | PREVIEW), &receipt));
  CHECK(ag_mock_wait(arena.file, &ticket, 1) == -ETIMEDOUT);
  for (i = 0; i < 2; ++i) {
    rivals[i].ep = &arena.endpoint;
    rivals[i].fault = fault;
    CHECK(!pthread_create(&threads[i], NULL, run_service, &rivals[i]));
  }
  for (i = 0; i < 2; ++i) {
    CHECK(!pthread_join(threads[i], NULL));
    if (rivals[i].status == 0) {
      CHECK(rivals[i].commit.restored_bytes == PAGE && rivals[i].commit.displaced == 2);
    } else {
      CHECK(rivals[i].status == -ESTALE && !rivals[i].commit.ticket);
    }
  }
  CHECK(rivals[0].status != rivals[1].status);
  CHECK(!ag_mock_wait(arena.file, &ticket, 5000));
  CHECK(!ag_mock_executor_stop(worker, &stats));
  CHECK(stats.completed == 1 && stats.attempted >= 2 && !stats.result);
  observed = read_value(arena, BASE + PAGE);
  CHECK(observed == 0xfedcba9876543210ULL);
  no_fault(arena);
  arena_close(arena);
}

int main(void) {
  direct();
  replies();
  replay();
  return pass("managed service UAPI, receipts and competing resolvers");
}

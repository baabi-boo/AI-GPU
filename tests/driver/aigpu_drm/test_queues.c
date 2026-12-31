// SPDX-License-Identifier: Apache-2.0
#include "queue_fixture.h"

static void lifetime(void) {
  struct arena arena = arena_with_lanes(PAGE, PAGE, 1ULL << 63);
  const struct ag_endpoint *api = &arena.endpoint;
  struct ag_mock_file *other = client(arena.device, 100, 1);
  struct ag_endpoint peer = bind_client(other);
  struct drm_aigpu_query query;
  struct drm_aigpu_queue q;
  struct drm_aigpu_step progress;
  struct ag_batch batch = {0};
  struct ag_ticket ticket, excess;
  struct ag_submission request;
  __u64 handle;
  __u32 capacity;

  INIT(query);
  CHECK(!CALL(arena.file, QUERY, query));
  CHECK(query.capabilities & DRM_AIGPU_CAP_SOFTWARE_QUEUES);
  CHECK(ag_queue_new(api, arena.context, 0, 4, &q) == -EACCES);
  CHECK(ag_queue_new(api, arena.context, 64, 4, &q) == -EINVAL);
  CHECK(ag_queue_new(api, arena.context, 63, 4, NULL) == -EINVAL);
  CHECK(ag_queue_info(api, arena.context, 1, NULL) == -EINVAL);
  CHECK(ag_queue_info(api, 0, 1, &q) == -EINVAL);
  CHECK(ag_step(api, arena.context, 0, &progress) == -EINVAL);
  CHECK(ag_step(api, arena.context, 65, &progress) == -EINVAL);
  for (capacity = 0; capacity <= 257; ++capacity) {
    if (capacity < 4 || (capacity & (capacity - 1))) {
      CHECK(ag_queue_new(api, arena.context, 63, capacity, &q) == -EINVAL);
      continue;
    }
    handle = new_queue(arena, 63, capacity);
    CHECK(!ag_queue_drain(api, arena.context, handle));
    CHECK(!ag_queue_drain(api, arena.context, handle));
    CHECK(info(arena, handle).state == DRM_AIGPU_QUEUE_CLOSED);
    CHECK(!ag_queue_delete(api, arena.context, handle));
  }
  handle = new_queue(arena, 63, 4);
  CHECK(ag_queue_new(api, arena.context, 63, 4, &q) == -EBUSY);
  CHECK(ag_queue_info(&peer, arena.context, handle, &q) == -ENOENT);
  CHECK(ag_queue_delete(api, arena.context, handle) == -EBUSY);
  CHECK(!ag_batch_fence(&batch, 1));
  CHECK(!ag_batch_fence(&batch, 2));
  CHECK(!ag_batch_fence(&batch, 3));
  ticket = post(arena, handle, &batch, 1, 0, 0);
  CHECK(ag_queue_drain(api, arena.context, handle) == -EBUSY);
  CHECK(ag_ticket_status(api, &ticket) == -EINPROGRESS);
  CHECK(inspect(arena, ticket).state == DRM_AIGPU_COMMAND_STAGED);
  CHECK(ag_drive(api, &ticket, 0, NULL) == -ETIMEDOUT);
  CHECK(ag_drive(api, &ticket, 1, &progress) == -EINPROGRESS);
  CHECK(progress.staged == 1ULL << 63 && !progress.attempted && !progress.moved);
  excess = at(ticket, 4);
  CHECK(ag_ticket_status(api, &excess) == -ENOENT);
  CHECK(ag_ring(api, &excess, 0) == -ERANGE);
  CHECK(ag_ring(api, &ticket, 2) == -ESTALE);
  request = (struct ag_submission){arena.context, handle, 1, 3, 7, 1};
  CHECK(ag_submit_batch(api, &request, &batch, &excess) == -EBUSY);
  request.publish = 0;
  CHECK(ag_submit_batch(api, &request, &batch, &excess) == -ENOSPC);
  CHECK(excess.sequence == 4);
  excess = at(ticket, 2);
  CHECK(!ag_ring(api, &excess, 0));
  CHECK(ag_ring(api, &excess, 2) == -ERANGE);
  CHECK(inspect(arena, excess).state == DRM_AIGPU_COMMAND_POSTED);
  CHECK(inspect(arena, ticket).state == DRM_AIGPU_COMMAND_STAGED);
  progress = step(arena, 1);
  CHECK(progress.moved == 1 && progress.serial == 1 && progress.ready == 1ULL << 63);
  CHECK(progress.staged == progress.ready && !progress.failed && !progress.written_bytes);
  CHECK(ag_queue_drain(api, arena.context, handle) == -EBUSY);
  CHECK(!ag_drive(api, &excess, 1, &progress));
  CHECK(progress.serial == 2 && !progress.ready && progress.staged == 1ULL << 63);
  CHECK(!ag_ring(api, &ticket, 2));
  CHECK(!ag_queue_drain(api, arena.context, handle));
  CHECK(ag_ring(api, &ticket, 3) == -EPIPE);
  CHECK(ag_submit_batch(api, &request, &batch, &excess) == -EPIPE);
  CHECK(info(arena, handle).state == DRM_AIGPU_QUEUE_DRAINING);
  CHECK(!ag_drive(api, &ticket, 1, NULL));
  CHECK(!ag_drive(api, &ticket, 0, NULL));
  CHECK(!ag_queue_abort(api, arena.context, handle));
  q = info(arena, handle);
  CHECK(q.state == DRM_AIGPU_QUEUE_CLOSED && q.completed == 3 && q.last_serial == 3);
  CHECK(!ag_queue_delete(api, arena.context, handle));
  CHECK(ag_ticket_status(api, &ticket) == -ENOENT);
  CHECK(new_queue(arena, 63, 4) > handle);
  CHECK(!ag_mock_close(other));
  arena_close(arena);
}

static void wrapping(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  __u64 handle = new_queue(arena, 0, 4);
  struct ag_batch batch = {0};
  struct ag_submission request = {arena.context, handle, 1, 0, 0, 0};
  struct ag_ticket first = {arena.context, handle, 1};
  struct ag_ticket tail;
  struct drm_aigpu_inspect saved;
  __u64 i;

  CHECK(!ag_batch_fence(&batch, 1));
  for (i = 0; i < 256; ++i) {
    struct drm_aigpu_inspect result;

    tail = post(arena, handle, &batch, 1, i, 1);
    result = inspect(arena, tail);
    CHECK(result.cookie == ~i && result.revision == 1);
    CHECK(!result.attempts && !result.last_serial);
    CHECK(step(arena, 64).moved == 1);
    result = inspect(arena, tail);
    CHECK(result.attempts == 1 && result.last_serial == i + 1);
    CHECK(result.state == DRM_AIGPU_COMMAND_COMPLETE && !result.error);
    CHECK(!ag_ticket_status(&arena.endpoint, &first));
    CHECK(ag_inspect(&arena.endpoint, &first, &saved) == (i < 4 ? 0 : -ESTALE));
    CHECK(ag_submit_batch(&arena.endpoint, &request, &batch, &tail) == -ESTALE);
  }
  CHECK(saved.cookie == UINT64_MAX && saved.sequence == 1);
  tail = post(arena, handle, &batch, 1, 256, 1);
  CHECK(!ag_queue_abort(&arena.endpoint, arena.context, handle));
  CHECK(!ag_queue_abort(&arena.endpoint, arena.context, handle));
  CHECK(ag_queue_drain(&arena.endpoint, arena.context, handle) == -EPIPE);
  CHECK(ag_ticket_status(&arena.endpoint, &tail) == -ECANCELED);
  CHECK(inspect(arena, tail).state == DRM_AIGPU_COMMAND_CANCELED);
  CHECK(!ag_ticket_status(&arena.endpoint, &first));
  CHECK(!step(arena, 64).attempted);
  CHECK(!ag_queue_delete(&arena.endpoint, arena.context, handle));
  arena_close(arena);
}

static void atomic_submit(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  __u64 handle = new_queue(arena, 0, 8);
  struct ag_instruction fence = {1, 0, 0, DRM_AIGPU_CMD_FENCE};
  struct drm_aigpu_submit request;
  struct ag_batch batch = {0};
  struct ag_submission submit = {arena.context, handle, 1, 0, 0, 1};
  struct ag_ticket output = {0, 0, 999};
  struct drm_aigpu_inspect record;
  struct ag_ticket invalid = {arena.context, handle, 0};

  INIT(request);
  request.context = arena.context;
  request.queue = handle;
  request.revision = 1;
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  request.count = DRM_AIGPU_MAX_LINES + 1;
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  request.count = 2;
  CHECK(ag_packet_write(&request.lines[0], 0, &fence) == 8);
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  request.lines[1].bytes[0] = 0x81;
  CHECK(CALL(arena.file, SUBMIT, request) == -EOPNOTSUPP);
  request.count = 1;
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  request.lines[1].bytes[0] = 0;
  request.lines[0].bytes[63] = 1;
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  request.lines[0].bytes[63] = 0;
  request.publish = 2;
  CHECK(CALL(arena.file, SUBMIT, request) == -EINVAL);
  CHECK(!info(arena, handle).submitted);
  CHECK(ag_inspect(&arena.endpoint, &invalid, &record) == -ENOENT);
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -EINVAL);
  CHECK(!ag_batch_fence(&batch, 1));
  CHECK(!ag_batch_signal(&batch, BASE, 112));
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -EFAULT);
  map_all(arena, SYSTEM, PAGE);
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -ESTALE);
  submit.revision = 2;
  submit.expected = UINT64_MAX;
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -EOVERFLOW);
  submit.expected = 0;
  CHECK(!apply(arena, &submit.revision, protect(BASE, PAGE, READ)));
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -EACCES);
  CHECK(!info(arena, handle).submitted && output.sequence == 999);
  CHECK(!apply(arena, &submit.revision, protect(BASE, PAGE, RW)));
  CHECK(!ag_batch_move(&batch, BASE + PAGE - 1, BASE, 2));
  CHECK(ag_submit_batch(&arena.endpoint, &submit, &batch, &output) == -EFAULT);
  CHECK(!info(arena, handle).submitted);
  CHECK(!read_value(arena, BASE));
  arena_close(arena);
}

static int corrupt(void *opaque, unsigned int command, void *payload, size_t bytes) {
  int rc = ag_mock_ioctl(opaque, command, payload, bytes);

  if (rc) {
    return rc;
  }
  switch (command) {
  case DRM_IOCTL_AIGPU_QUEUE:
    ((struct drm_aigpu_queue *)payload)->attempts++;
    break;
  case DRM_IOCTL_AIGPU_SUBMIT:
    ((struct drm_aigpu_submit *)payload)->last++;
    break;
  case DRM_IOCTL_AIGPU_DOORBELL:
    ((struct drm_aigpu_doorbell *)payload)->through++;
    break;
  case DRM_IOCTL_AIGPU_INSPECT:
    ((struct drm_aigpu_inspect *)payload)->error = -ESTALE;
    break;
  case DRM_IOCTL_AIGPU_STEP:
    ((struct drm_aigpu_step *)payload)->read_bytes = UINT64_MAX;
    break;
  default:
    return -EINVAL;
  }
  return 0;
}

static void reply_validation(void) {
  struct arena arena = arena_open(PAGE, PAGE);
  __u64 handle = new_queue(arena, 0, 8);
  struct ag_endpoint broken = { .opaque = arena.file, .request = corrupt };
  struct ag_batch batch = {0};
  struct ag_submission submit = {arena.context, handle, 1, 0, 0, 0};
  struct ag_ticket ticket = {arena.context, handle, 1};
  struct drm_aigpu_inspect record = {0};
  struct drm_aigpu_step progress = {0};

  CHECK(!ag_batch_fence(&batch, 3));
  CHECK(ag_submit_batch(&broken, &submit, &batch, &ticket) == -EPROTO);
  CHECK(ticket.sequence == 1);
  CHECK(ag_ring(&broken, &ticket, 0) == -EPROTO);
  CHECK(ag_inspect(&broken, &ticket, &record) == -EPROTO);
  CHECK(!record.context);
  CHECK(ag_step(&broken, arena.context, 1, &progress) == -EPROTO);
  CHECK(!progress.serial);
  CHECK(ag_ticket_status(&broken, &ticket) == -EPROTO);
  CHECK(!ag_ticket_status(&arena.endpoint, &ticket));
  reset(arena);
  CHECK(ag_ticket_status(&arena.endpoint, &ticket) == -EIO);
  arena_close(arena);
}

int main(void) {
  lifetime();
  wrapping();
  atomic_submit();
  reply_validation();
  return pass("queue lifecycle, ring generations and doorbells");
}

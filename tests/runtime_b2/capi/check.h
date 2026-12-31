// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_C_CHECK_H
#define AIGPU_C_CHECK_H

#include <aigpu.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(expr) do { \
  if (!(expr)) { \
    fprintf(stderr, "%s:%d failed: %s\n", __FILE__, __LINE__, #expr); \
    abort(); \
  } \
} while (0)

#define EXPECT(code, expr) do { \
  aigpuResult check_status = (expr); \
  if (check_status != (code)) { \
    fprintf(stderr, "%s:%d %s expected %s, got %s (%s)\n", __FILE__, __LINE__, #expr, \
            aigpuResultName(code), aigpuResultName(check_status), aigpuLastError()); \
    abort(); \
  } \
} while (0)

#define OK(expr) EXPECT(AIGPU_SUCCESS, expr)
#define DROP(object) OK(aigpuRelease(object))
#define COUNT(items) (sizeof(items) / sizeof((items)[0]))

static inline aigpuContext host(void) {
  aigpuContext ctx;
  OK(aigpuContextCreateHost(NULL, &ctx));
  return ctx;
}

static inline aigpuStream stream(aigpuContext ctx) {
  aigpuStream lane;
  OK(aigpuStreamCreate(ctx, AIGPU_PRIORITY_NORMAL, &lane));
  return lane;
}

static inline aigpuBuffer allocate(aigpuContext ctx, size_t bytes) {
  aigpuBuffer storage;
  OK(aigpuBufferAllocate(ctx, bytes, &storage));
  return storage;
}

static inline void complete(aigpuTicket ticket) {
  OK(aigpuTicketWait(ticket, AIGPU_WAIT_FOREVER, NULL));
  DROP(ticket);
}

static inline aigpuTicket submit(aigpuStream lane, aigpuCommand command) {
  aigpuTicket ticket;
  OK(aigpuStreamSubmit(lane, command, 0, NULL, &ticket));
  DROP(command);
  return ticket;
}

static inline void run(aigpuStream lane, aigpuCommand command) {
  complete(submit(lane, command));
}

static inline void upload(aigpuStream lane, aigpuBuffer buffer, const void* data, size_t bytes) {
  aigpuTicket ticket;
  OK(aigpuStreamUpload(lane, buffer, data, bytes, &ticket));
  complete(ticket);
}

static inline void readback(aigpuStream lane, aigpuBuffer buffer, void* data, size_t bytes) {
  aigpuReadback result;
  size_t received;
  OK(aigpuStreamDownload(lane, buffer, &result));
  OK(aigpuReadbackCopy(result, data, bytes, &received));
  CHECK(received == bytes);
  DROP(result);
}

static inline void fail_work(aigpuStream lane, aigpuCommand command, aigpuResult status) {
  aigpuTicket ticket = submit(lane, command);
  aigpuCompletion completion;
  EXPECT(status, aigpuTicketWait(ticket, AIGPU_WAIT_FOREVER, &completion));
  CHECK(completion.status == status && completion.cause == status && completion.origin);
  DROP(ticket);
  OK(aigpuStreamReset(lane));
}

#endif

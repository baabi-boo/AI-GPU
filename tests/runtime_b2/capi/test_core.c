// SPDX-License-Identifier: Apache-2.0
#include "check.h"

#include <aigpu/profile.h>

static void handles(void) {
  CHECK(aigpuApiVersion() == AIGPU_API_VERSION);
  CHECK(!strcmp(aigpuResultName(UINT32_MAX), "unknown"));
  const char* names[] = {
      "success", "pending", "timeout", "invalid_argument", "out_of_range", "invalid_handle",
      "wrong_context", "out_of_memory", "queue_full", "busy", "closed", "retired", "cancelled",
      "dependency_failed", "would_deadlock", "callback_failed", "not_supported", "io_error",
      "backend_error", "malformed_data", "internal_error", "unmapped", "access_denied"};
  for (size_t i = 0; i < COUNT(names); ++i) {
    CHECK(!strcmp(names[i], aigpuResultName((uint32_t)i)));
  }
  EXPECT(AIGPU_INVALID_HANDLE, aigpuRetain(0));
  CHECK(*aigpuLastError());
  EXPECT(AIGPU_INVALID_HANDLE, aigpuRelease(UINT64_MAX));
  aigpuContextOptions options;
  OK(aigpuContextOptionsInit(&options));
  CHECK(*aigpuLastError() == 0);
  CHECK(options.struct_size == sizeof(options));
  aigpuContext ctx = 99;
  --options.struct_size;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextCreateHost(&options, &ctx));
  CHECK(ctx == 99);
  ++options.struct_size;
  options.workers = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextCreateHost(&options, &ctx));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextCreateHost(NULL, NULL));
  CHECK(ctx == 99);
  options.workers = 1;
  options.memory_limit = 4096;
  options.slab_size = 4096;
  options.cache_limit = 4096;
  OK(aigpuContextCreateHost(&options, &ctx));
  aigpuObjectType type = 0;
  OK(aigpuHandleType(ctx, &type));
  CHECK(type == AIGPU_TYPE_CONTEXT);
  OK(aigpuRetain(ctx));
  DROP(ctx);
  uint64_t id;
  OK(aigpuContextId(ctx, &id));
  CHECK(id != 0);
  aigpuStream lane;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuStreamCreate(ctx, 258, &lane));
  OK(aigpuStreamCreate(ctx, AIGPU_PRIORITY_HIGH, &lane));
  EXPECT(AIGPU_INVALID_HANDLE, aigpuContextId(lane, &id));
  aigpuStreamInfo info;
  OK(aigpuStreamGetInfo(lane, &info));
  CHECK(info.priority == AIGPU_PRIORITY_HIGH && info.id > 0);
  aigpuBuffer buf = allocate(ctx, 4096);
  EXPECT(AIGPU_OUT_OF_MEMORY, aigpuBufferAllocate(ctx, 1, &buf));
  aigpuPoolStats stats;
  OK(aigpuContextPoolStats(ctx, &stats));
  CHECK(stats.live_buffers == 1 && stats.live_bytes == 4096);
  DROP(buf);
  aigpuBuffer another = allocate(ctx, 4);
  CHECK(buf != another);
  EXPECT(AIGPU_INVALID_HANDLE, aigpuRelease(buf));
  EXPECT(AIGPU_INVALID_HANDLE, aigpuHandleType(buf, &type));
  EXPECT(AIGPU_INVALID_HANDLE, aigpuRetain(buf));
  DROP(another);
  size_t reclaimed;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextTrim(ctx, 0, NULL));
  OK(aigpuContextTrim(ctx, 0, &reclaimed));
  CHECK(reclaimed == 4096);
  OK(aigpuContextPoolStats(ctx, &stats));
  CHECK(stats.live_buffers == 0 && stats.reserved_bytes == 0 && stats.slab_evictions > 0);
  OK(aigpuStreamQuery(lane, NULL));
  OK(aigpuContextClose(ctx));
  EXPECT(AIGPU_CLOSED, aigpuBufferAllocate(ctx, 8, &another));
  OK(aigpuContextClose(ctx));
  DROP(ctx);
  DROP(lane);
}

static void transfers(void) {
  aigpuContext ctx = host();
  aigpuStream producer = stream(ctx);
  aigpuStream consumer = stream(ctx);
  aigpuBuffer storage = allocate(ctx, 128);
  aigpuBuffer a, b;
  OK(aigpuBufferSlice(storage, 0, 64, &a));
  OK(aigpuBufferSlice(storage, 64, 64, &b));
  aigpuBufferInfo info;
  OK(aigpuBufferGetInfo(b, &info));
  CHECK(info.offset == 64 && info.bytes == 64 && info.active);
  uint32_t flag;
  OK(aigpuBufferContains(storage, b, &flag));
  CHECK(flag);
  OK(aigpuBufferOverlaps(a, b, &flag));
  CHECK(!flag);
  OK(aigpuBufferOverlaps(a, storage, &flag));
  CHECK(flag);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuBufferSlice(storage, SIZE_MAX, 1, &b));
  uint8_t data[64];
  for (size_t i = 0; i < 64; ++i) {
    data[i] = (uint8_t)(i * 17);
  }
  aigpuEvent event;
  OK(aigpuEventCreate(&event));
  aigpuTicket posted, first, snapshot, second, fence;
  EXPECT(AIGPU_INVALID_HANDLE, aigpuEventSnapshot(event, NULL, &snapshot));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuStreamUpload(producer, a, data, 64, NULL));
  aigpuQueueStats stats;
  OK(aigpuContextQueueStats(ctx, &stats));
  CHECK(!stats.submitted);
  OK(aigpuStreamUpload(producer, a, data, 64, &posted));
  memset(data, 0, sizeof(data));
  uint64_t generation;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuEventRecord(event, producer, &first, &first));
  OK(aigpuEventRecord(event, producer, &generation, &first));
  CHECK(generation == 1);
  OK(aigpuEventSnapshot(event, &generation, &snapshot));
  CHECK(generation == 1);
  OK(aigpuEventWait(event, consumer, &fence));
  OK(aigpuEventRecord(event, producer, &generation, &second));
  CHECK(generation == 2);
  uint64_t id1, id2, id3;
  OK(aigpuTicketId(first, &id1));
  OK(aigpuTicketId(snapshot, &id2));
  OK(aigpuTicketId(second, &id3));
  CHECK(id1 == id2 && id1 < id3 && first != snapshot);
  DROP(event);
  DROP(first);
  DROP(snapshot);
  DROP(second);
  DROP(fence);
  aigpuTicket copied;
  OK(aigpuStreamCopy(consumer, b, a, &copied));
  aigpuReadback read;
  OK(aigpuStreamDownload(consumer, b, &read));
  aigpuTicket captured;
  OK(aigpuReadbackTicket(read, &captured));
  OK(aigpuStreamWait(producer, captured, &fence));
  aigpuTicket filled;
  OK(aigpuStreamFill(producer, storage, 55, &filled));
  complete(filled);
  DROP(fence);
  DROP(posted);
  complete(copied);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuTicketWait(captured, UINT64_MAX - 1, NULL));
  OK(aigpuTicketQuery(captured, NULL));
  OK(aigpuTicketCancel(captured, &flag));
  CHECK(!flag);
  size_t bytes;
  OK(aigpuReadbackCopy(read, NULL, 0, &bytes));
  CHECK(bytes == sizeof(data));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuReadbackCopy(read, data, 63, &bytes));
  CHECK(bytes == sizeof(data) && data[2] == 0);
  OK(aigpuReadbackCopy(read, data, sizeof(data), &bytes));
  for (size_t i = 0; i < 64; ++i) {
    CHECK(data[i] == (uint8_t)(i * 17));
  }
  DROP(read);
  readback(consumer, b, data, sizeof(data));
  CHECK(data[0] == 55 && data[63] == 55);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuStreamRetire(producer, a, &fence));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuStreamRetire(producer, storage, NULL));
  OK(aigpuStreamRetire(producer, storage, &fence));
  complete(fence);
  OK(aigpuBufferGetInfo(a, &info));
  CHECK(!info.active);
  EXPECT(AIGPU_RETIRED, aigpuStreamFill(consumer, b, 0, &fence));
  DROP(a);
  DROP(b);
  DROP(storage);
  DROP(consumer);
  DROP(producer);
  DROP(ctx);
  aigpuProfile profile;
  OK(aigpuTicketProfile(captured, &profile));
  CHECK(!strcmp(profile.kind, "download") && profile.bytes_read == 64);
  complete(captured);
}

static void command_snapshots(void) {
  aigpuContextOptions options;
  OK(aigpuContextOptionsInit(&options));
  options.trace_capacity = 4;
  aigpuContext ctx;
  OK(aigpuContextCreateHost(&options, &ctx));
  aigpuStream lane = stream(ctx);
  aigpuBuffer a = allocate(ctx, 4);
  aigpuBuffer b = allocate(ctx, 4);
  aigpuCommand marker, input, copy, pattern;
  char long_label[258];
  memset(long_label, 'x', sizeof(long_label) - 1);
  long_label[257] = 0;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandMarker(long_label, &marker));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandMarker("", &marker));
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandMarker(NULL, &marker));
  long_label[256] = 0;
  OK(aigpuCommandMarker(long_label, &marker));
  char text[257];
  size_t length;
  OK(aigpuCommandLabel(marker, text, sizeof(text), &length));
  CHECK(length == 257 && !strcmp(text, long_label));
  OK(aigpuCommandKind(marker, text, sizeof(text), &length));
  CHECK(!strcmp(text, "marker"));
  uint8_t data[4] = {1, 3, 5, 7};
  OK(aigpuCommandUpload(a, data, 4, &input));
  OK(aigpuCommandCopy(b, a, &copy));
  OK(aigpuCommandFill(a, data, 2, &pattern));
  memset(data, 0, 4);
  run(lane, marker);
  run(lane, input);
  run(lane, copy);
  run(lane, pattern);
  readback(lane, a, data, 4);
  CHECK(!memcmp(data, (uint8_t[]){1, 3, 1, 3}, 4));
  readback(lane, b, data, 4);
  CHECK(!memcmp(data, (uint8_t[]){1, 3, 5, 7}, 4));
  OK(aigpuContextSynchronize(ctx, AIGPU_WAIT_FOREVER, NULL));
  aigpuQueueStats qs;
  OK(aigpuContextQueueStats(ctx, &qs));
  CHECK(qs.submitted == 6 && qs.succeeded == 6 && qs.dropped_traces == 2);
  aigpuTrace trace;
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuContextTakeTrace(ctx, NULL));
  OK(aigpuContextTakeTrace(ctx, &trace));
  EXPECT(AIGPU_BUSY, aigpuContextTakeTrace(ctx, &trace));
  DROP(a);
  DROP(b);
  DROP(lane);
  DROP(ctx);

  aigpuTimelineStats stats;
  OK(aigpuTraceStats(trace, &stats));
  CHECK(stats.commands == 4 && stats.started == 4 && stats.succeeded == 4);
  CHECK(stats.declared_read_bytes == 12 && stats.declared_write_bytes == 8);
  CHECK(stats.work_ns == stats.occupied_ns && stats.peak_concurrency <= 1);
  aigpuProfile record;
  OK(aigpuTraceRecord(trace, 0, &record));
  CHECK(!strcmp(record.kind, "copy") && record.job == 3);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuTraceRecord(trace, 4, &record));
  OK(aigpuTraceStreamStats(trace, record.stream, &stats));
  CHECK(stats.commands == 4);
  OK(aigpuTraceWorkerStats(trace, record.worker, &stats));
  CHECK(stats.started > 0);
  OK(aigpuTraceKindStats(trace, "download", &stats));
  CHECK(stats.commands == 2);
  OK(aigpuTraceLabelStats(trace, "pattern fill", &stats));
  CHECK(stats.commands == 1);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuTraceLabelStats(trace, "typo", &stats));
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuTraceKindStats(trace, "unknown", &stats));
  OK(aigpuTraceJson(trace, NULL, 0, &length));
  char* json = malloc(length);
  CHECK(json && length > 2);
  OK(aigpuTraceJson(trace, json, length, &length));
  CHECK(strlen(json) + 1 == length && json[0] == '{' && strstr(json, "download"));
  free(json);
  DROP(trace);
}

int main(void) {
  handles();
  transfers();
  command_snapshots();
  puts("runtime_b2 C API core: PASS");
  return 0;
}

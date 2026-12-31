// SPDX-License-Identifier: Apache-2.0
#include "check.h"

#include <aigpu/memory.h>

enum { PAGE = 4096 };

static aigpuResult exchange(void* opaque, const aigpuArgument* args, size_t count) {
  CHECK(count == 2 && args[0].bytes == PAGE && args[1].bytes == PAGE);
  CHECK(args[0].mode == AIGPU_READ_WRITE && args[1].mode == AIGPU_READ_WRITE);
  for (size_t i = 0; i < PAGE; ++i) {
    uint8_t a = ((const uint8_t*)args[0].input)[i];
    uint8_t b = ((const uint8_t*)args[1].input)[i];
    ((uint8_t*)args[0].output)[i] = b;
    ((uint8_t*)args[1].output)[i] = a;
  }
  return *(aigpuResult*)opaque;
}

static void check_data(aigpuStream lane, aigpuBuffer storage, uint8_t expected) {
  uint8_t bytes[PAGE];
  readback(lane, storage, bytes, PAGE);
  for (size_t i = 0; i < PAGE; ++i) {
    CHECK(bytes[i] == expected);
  }
}

static void sparse(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuSpace space;
  aigpuSpaceOptions options;
  OK(aigpuSpaceOptionsInit(&options));
  CHECK(options.struct_size == sizeof(options));
  options.base = 4 * PAGE;
  options.bytes = 8 * PAGE;
  options.page_size = PAGE;
  options.fault_capacity = 2;
  OK(aigpuSpaceCreate(lane, &options, &space));
  aigpuReserveOptions layout;
  OK(aigpuReserveOptionsInit(&layout));
  layout.leading_guard_pages = 1;
  layout.trailing_guard_pages = 1;
  layout.alignment = 2 * PAGE;
  aigpuVirtualRange whole, first, second, last;
  OK(aigpuSpaceReserve(space, 3 * PAGE, &layout, &whole));
  aigpuVirtualInfo info;
  OK(aigpuVirtualGetInfo(whole, &info));
  CHECK(info.active && info.address == 6 * PAGE && info.bytes == 3 * PAGE && info.reservation_id);
  layout.address = 9 * PAGE;
  layout.alignment = PAGE;
  EXPECT(AIGPU_BUSY, aigpuSpaceReserve(space, PAGE, &layout, &last));
  OK(aigpuVirtualSlice(whole, 0, PAGE, &first));
  OK(aigpuVirtualSlice(whole, PAGE, PAGE, &second));
  OK(aigpuVirtualSlice(whole, 2 * PAGE, PAGE, &last));
  uint32_t overlaps;
  OK(aigpuVirtualOverlaps(first, second, &overlaps));
  CHECK(!overlaps);
  OK(aigpuVirtualOverlaps(whole, last, &overlaps));
  CHECK(overlaps);

  aigpuPhysicalMemory storage, backing;
  OK(aigpuSpaceAllocate(space, 2 * PAGE, &storage));
  OK(aigpuPhysicalSlice(storage, PAGE, PAGE, &backing));
  DROP(storage);
  aigpuPhysicalInfo location;
  OK(aigpuPhysicalGetInfo(backing, &location));
  CHECK(location.bytes == PAGE && location.offset == PAGE && location.allocation_id);
  aigpuCommand cmd;
  aigpuMappingEdit install[] = {
    {AIGPU_MAP, first, AIGPU_PERMIT_READ_WRITE, backing},
    {AIGPU_COMMIT, second, AIGPU_PERMIT_READ_WRITE, 0}
  };
  aigpuSpace other;
  OK(aigpuSpaceCreate(lane, NULL, &other));
  EXPECT(AIGPU_WRONG_CONTEXT, aigpuCommandVmEdit(other, COUNT(install), install, &cmd));
  DROP(other);
  EXPECT(AIGPU_INVALID_ARGUMENT, aigpuCommandVmEdit(space, 1, NULL, &cmd));
  OK(aigpuCommandVmEdit(space, COUNT(install), install, &cmd));
  DROP(backing);
  run(lane, cmd);
  aigpuSpaceStats stats;
  OK(aigpuSpaceGetStats(space, &stats));
  CHECK(stats.reservations == 1 && stats.guard_bytes == 2 * PAGE && stats.mapped_bytes == 2 * PAGE);
  CHECK(stats.reserved_bytes == 3 * PAGE && stats.mappings == 2 && stats.successful_edits == 1);
  size_t count;
  aigpuMappings snapshot;
  OK(aigpuSpaceInspect(space, whole, &snapshot, &count));
  CHECK(count == 3);
  aigpuMappingInfo mapping;
  OK(aigpuMappingsGet(snapshot, 0, &mapping));
  CHECK(mapping.address == info.address && mapping.bytes == PAGE);
  CHECK(mapping.allocation_id == location.allocation_id && mapping.physical_offset == PAGE);
  OK(aigpuMappingsGet(snapshot, 2, &mapping));
  CHECK(mapping.allocation_id == 0 && mapping.permission == AIGPU_PERMIT_NONE);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuMappingsGet(snapshot, count, &mapping));
  aigpuMappingEdit rollback[] = {
    {AIGPU_UNMAP, first, AIGPU_PERMIT_NONE, 0},
    {AIGPU_UNMAP, last, AIGPU_PERMIT_NONE, 0}
  };
  OK(aigpuCommandVmEdit(space, COUNT(rollback), rollback, &cmd));
  fail_work(lane, cmd, AIGPU_UNMAPPED);
  OK(aigpuCommandVmFill(space, first, 43, &cmd));
  run(lane, cmd);
  OK(aigpuCommandVmCopy(space, second, first, &cmd));
  run(lane, cmd);
  aigpuBuffer ordinary = allocate(ctx, PAGE);
  OK(aigpuCommandVmRead(space, ordinary, second, &cmd));
  run(lane, cmd);
  check_data(lane, ordinary, 43);
  OK(aigpuCommandVmFill(space, first, 128, &cmd));
  run(lane, cmd);
  aigpuCallback callback;
  aigpuResult status = AIGPU_SUCCESS;
  OK(aigpuCallbackCreate(exchange, &status, NULL, &callback));
  aigpuUse data = {ordinary, AIGPU_READ_WRITE};
  aigpuVirtualUse range = {first, AIGPU_READ_WRITE};
  OK(aigpuCommandVmHost(space, "exchange", 1, &range, 1, &data, callback, &cmd));
  DROP(callback);
  run(lane, cmd);
  check_data(lane, ordinary, 128);
  OK(aigpuCommandVmWrite(space, second, ordinary, &cmd));
  run(lane, cmd);
  OK(aigpuCommandVmRead(space, ordinary, first, &cmd));
  run(lane, cmd);
  check_data(lane, ordinary, 43);
  OK(aigpuCommandVmFill(space, whole, 17, &cmd));
  fail_work(lane, cmd, AIGPU_UNMAPPED);
  aigpuMappingEdit protect = {AIGPU_PROTECT, second, AIGPU_PERMIT_READ, 0};
  OK(aigpuCommandVmEdit(space, 1, &protect, &cmd));
  run(lane, cmd);
  OK(aigpuCommandVmFill(space, second, 18, &cmd));
  fail_work(lane, cmd, AIGPU_ACCESS_DENIED);
  OK(aigpuCommandVmRead(space, ordinary, second, &cmd));
  run(lane, cmd);
  check_data(lane, ordinary, 128);
  aigpuFaults faults, empty;
  OK(aigpuSpaceTakeFaults(space, &faults, &count));
  CHECK(count == 2);
  OK(aigpuSpaceTakeFaults(space, &empty, &count));
  CHECK(count == 0);
  DROP(empty);
  OK(aigpuCommandVmRelease(space, whole, AIGPU_REQUIRE_UNMAPPED, &cmd));
  fail_work(lane, cmd, AIGPU_BUSY);
  OK(aigpuCommandVmRelease(space, whole, AIGPU_DISCARD_MAPPINGS, &cmd));
  run(lane, cmd);
  OK(aigpuVirtualGetInfo(first, &info));
  CHECK(!info.active);
  DROP(last);
  DROP(second);
  DROP(first);
  DROP(whole);
  DROP(ordinary);
  DROP(space);
  DROP(lane);
  DROP(ctx);

  OK(aigpuMappingsGet(snapshot, 1, &mapping));
  CHECK(mapping.permission == AIGPU_PERMIT_READ_WRITE);
  aigpuAddressFault a, b;
  OK(aigpuFaultsGet(faults, 0, &a));
  OK(aigpuFaultsGet(faults, 1, &b));
  CHECK(a.sequence + 1 == b.sequence && a.reservation_id == info.reservation_id);
  CHECK(a.address == info.address + 2 * PAGE && a.cause == AIGPU_UNMAPPED);
  CHECK(b.address == info.address + PAGE && b.cause == AIGPU_ACCESS_DENIED);
  CHECK(a.mode == AIGPU_WRITE && b.mode == AIGPU_WRITE && !a.argument && !b.argument);
  DROP(faults);
  DROP(snapshot);
}

static void managed(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuManagedOptions options;
  OK(aigpuManagedOptionsInit(&options));
  CHECK(options.struct_size == sizeof(options));
  options.page_size = PAGE;
  options.resident_limit = 2 * PAGE;
  aigpuManagedBuffer memory, head, tail;
  OK(aigpuManagedAllocate(lane, 3 * PAGE + 9, &options, &memory));
  OK(aigpuManagedSlice(memory, 0, PAGE, &head));
  OK(aigpuManagedSlice(memory, 3 * PAGE, 9, &tail));
  aigpuManagedInfo info;
  OK(aigpuManagedGetInfo(tail, &info));
  CHECK(info.offset == 3 * PAGE && info.bytes == 9);
  uint32_t overlap;
  OK(aigpuManagedOverlaps(head, tail, &overlap));
  CHECK(!overlap);
  OK(aigpuManagedOverlaps(memory, tail, &overlap));
  CHECK(overlap);
  aigpuHostMapping map, conflict;
  OK(aigpuManagedMap(head, AIGPU_WRITE, &map));
  aigpuArgument data;
  OK(aigpuHostMappingData(map, &data));
  CHECK(data.output && !data.input && data.bytes == PAGE && data.mode == AIGPU_WRITE);
  memset(data.output, 9, PAGE);
  OK(aigpuRetain(map));
  DROP(map);
  EXPECT(AIGPU_BUSY, aigpuManagedMap(tail, AIGPU_READ, &conflict));
  aigpuCommand cmd;
  OK(aigpuCommandManagedFill(tail, 17, &cmd));
  fail_work(lane, cmd, AIGPU_BUSY);
  DROP(map);
  EXPECT(AIGPU_INVALID_HANDLE, aigpuHostMappingData(map, &data));

  aigpuBuffer ordinary = allocate(ctx, PAGE);
  aigpuAdvice advice = {AIGPU_PREFER_AUTOMATIC, 1, 1};
  OK(aigpuCommandAdvise(head, &advice, &cmd));
  run(lane, cmd);
  OK(aigpuCommandManagedRead(ordinary, head, &cmd));
  run(lane, cmd);
  check_data(lane, ordinary, 9);
  aigpuManagedStats stats;
  OK(aigpuManagedGetStats(memory, &stats));
  CHECK(stats.pages == 4 && stats.resident_pages == 2 && stats.read_ahead_pages == 1);
  CHECK(stats.host_mappings == 1 && !stats.mapped);
  OK(aigpuCommandManagedFill(head, 46, &cmd));
  run(lane, cmd);
  aigpuPages pages;
  size_t count;
  OK(aigpuManagedPages(memory, &pages, &count));
  CHECK(count == 4);
  aigpuCallback callback;
  aigpuResult status = AIGPU_MALFORMED_DATA;
  OK(aigpuCallbackCreate(exchange, &status, NULL, &callback));
  aigpuUse arg = {ordinary, AIGPU_READ_WRITE};
  OK(aigpuCommandManagedHost(head, AIGPU_READ_WRITE, "swap", 1, &arg, callback, &cmd));
  DROP(callback);
  OK(aigpuRetain(cmd));
  fail_work(lane, cmd, AIGPU_MALFORMED_DATA);
  check_data(lane, ordinary, 9);
  status = AIGPU_SUCCESS;
  run(lane, cmd);
  check_data(lane, ordinary, 46);
  OK(aigpuCommandFlush(head, &cmd));
  run(lane, cmd);
  OK(aigpuManagedMap(head, AIGPU_READ, &map));
  OK(aigpuHostMappingData(map, &data));
  CHECK(!data.output && data.input && data.bytes == PAGE);
  for (size_t i = 0; i < PAGE; ++i) {
    CHECK(((const uint8_t*)data.input)[i] == 9);
  }
  DROP(map);
  OK(aigpuCommandManagedWrite(head, ordinary, &cmd));
  run(lane, cmd);
  OK(aigpuCommandPrefetch(memory, AIGPU_LOCATION_POOL, &cmd));
  fail_work(lane, cmd, AIGPU_OUT_OF_MEMORY);
  OK(aigpuCommandPrefetch(memory, AIGPU_LOCATION_BACKING, &cmd));
  run(lane, cmd);
  OK(aigpuManagedGetStats(memory, &stats));
  CHECK(!stats.resident_pages && !stats.dirty_pages && stats.writebacks >= 2);
  OK(aigpuManagedMap(memory, AIGPU_READ_WRITE, &map));
  DROP(head);
  DROP(tail);
  DROP(memory);
  DROP(ordinary);
  DROP(lane);
  DROP(ctx);
  OK(aigpuHostMappingData(map, &data));
  CHECK(data.input && data.output && data.bytes == 3 * PAGE + 9);
  for (size_t i = 0; i < data.bytes; ++i) {
    CHECK(((const uint8_t*)data.input)[i] == (i < PAGE ? 46 : 0));
  }
  DROP(map);
  aigpuPageInfo page;
  OK(aigpuPagesGet(pages, 0, &page));
  CHECK(page.location == AIGPU_LOCATION_POOL && page.dirty && page.last_access);
  CHECK(page.advice.read_mostly && page.advice.read_ahead == 1);
  OK(aigpuPagesGet(pages, 3, &page));
  CHECK(page.bytes == 9 && page.offset == 3 * PAGE && !page.dirty);
  EXPECT(AIGPU_OUT_OF_RANGE, aigpuPagesGet(pages, 4, &page));
  DROP(pages);
}

int main(void) {
  sparse();
  managed();
  puts("runtime_b2 C memory: PASS");
  return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void archive(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion view = storage(lease, 4 * PAGE, LOCAL);
  uint8_t input[4 * PAGE];
  random_bytes(input, sizeof(input), 229);
  OK(aigpuDrmRegionWrite(view, input, sizeof(input), 0));
  aigpuDrmBinding source = {"token", view, 0};
  aigpuDrmImage a, b;
  OK(aigpuDrmImageCreate(lease, 1, &source, NULL, &a));
  aigpuDrmRegion last = slice(view, 3 * PAGE, PAGE);
  fill(last, 1);
  DROP(last);
  OK(aigpuDrmImageCreate(lease, 1, &source, NULL, &b));
  aigpuDrmDelta delta;
  OK(aigpuDrmDeltaCreate(a, b, &delta));
  aigpuDrmRetention limits;
  OK(aigpuDrmRetentionInit(&limits));
  limits.entries = 3;
  aigpuDrmJournal journal;
  OK(aigpuDrmJournalCreate(&limits, &journal));
  aigpuDrmRevision revision;
  uint64_t expected = 0;
  INVALID(aigpuDrmJournalAppend(journal, a, &expected, NULL));
  OK(aigpuDrmJournalAppend(journal, a, &expected, &revision));
  CHECK(revision.number == 1 && !revision.dependency);
  BUSY(aigpuDrmJournalAppend(journal, b, &expected, &revision));
  OK(aigpuDrmJournalApply(journal, delta, 1, &revision));
  CHECK(revision.number == 2 && revision.depth == 1 && revision.dependency == 1);
  aigpuDrmLog log;
  OK(aigpuDrmJournalLog(journal, &log));
  aigpuDrmRecord record;
  OK(aigpuDrmJournalRecord(journal, 0, &record));
  OK(aigpuDrmJournalCompact(journal, 0));
  aigpuDrmImage image;
  RANGE(aigpuDrmJournalRead(journal, 1, &image));
  OK(aigpuDrmJournalRead(journal, 2, &image));
  aigpuDrmImageInfo info;
  OK(aigpuDrmImageGet(image, AIGPU_DRM_EXACT, &info));
  CHECK(info.checksum == revision.checksum);
  DROP(image);
  DROP(journal);
  DROP(delta);
  DROP(b);
  DROP(lease);
  DROP(view);

  aigpuDrmLogInfo entries;
  OK(aigpuDrmLogGet(log, &entries));
  CHECK(entries.latest == 2 && entries.entries == 2);
  aigpuDrmRevision old;
  OK(aigpuDrmLogAt(log, 0, &old));
  CHECK(old.number == 1 && old.bytes + revision.bytes == entries.retained_bytes);
  OK(aigpuDrmRecordGet(record, &old));
  CHECK(old.dependency == 1 && old.checksum == revision.checksum);
  size_t length;
  OK(aigpuDrmRecordEncode(record, input, sizeof(input), &length));
  CHECK(length == old.bytes);
  OK(aigpuDrmDeltaDecode(input, length, NULL, &delta));
  OK(aigpuDrmDeltaApply(a, delta, NULL, &image));
  OK(aigpuDrmImageGet(image, AIGPU_DRM_EXACT, &info));
  CHECK(info.checksum == old.checksum);
  DROP(image);
  DROP(a);
  DROP(delta);
  DROP(log);
  DROP(record);
}

static void dispatch(void) {
  aigpuContext ctx = host();
  aigpuStream lane = stream(ctx);
  aigpuDrmLease lease = reserve();
  aigpuDrmBridge bridge;
  OK(aigpuDrmBridgeCreate(lane, lease, &bridge));
  aigpuDrmRegion view = mapped(lease, 8, SYSTEM);
  aigpuDrmJournal journal;
  OK(aigpuDrmJournalCreate(NULL, &journal));
  aigpuDrmBinding source = {"N", view, 0};
  aigpuCommand capture;
  uint64_t expected = 0;
  OK(aigpuDrmCommandCapture(bridge, journal, 1, &source, &expected, &capture));
  source.name[0] = 'M';
  expected = 123;
  fill(view, 31);
  DROP(view);
  DROP(bridge);
  DROP(lease);
  OK(aigpuRetain(capture));
  run(lane, capture);
  fail_work(lane, capture, AIGPU_BUSY);
  aigpuDrmImage image;
  OK(aigpuDrmJournalRead(journal, 0, &image));
  uint8_t byte;
  OK(aigpuDrmImageRead(image, "N", 1, &byte, 1));
  CHECK(byte == 31);
  DROP(journal);
  DROP(image);
  DROP(lane);
  DROP(ctx);
}

int main(void) {
  archive();
  dispatch();
  puts("runtime_b2 DRM C checkpoint journal, stable records and stream checkpoint: PASS");
  return 0;
}

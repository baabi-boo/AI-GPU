// SPDX-License-Identifier: Apache-2.0
#include "image.hpp"

using namespace aigpu::b2::drm;
using namespace aigpu::b2::capi;
using aigpu::b2::Command;

namespace {

aigpuDrmRevision describe(const Revision& r) {
  return {r.number, r.dependency, r.checksum, r.bytes, r.expanded_bytes, r.depth};
}

std::optional<uint64_t> expected_revision(const uint64_t* pointer) {
  if (pointer) {
    return *pointer;
  }
  return {};
}

} // namespace

aigpuResult aigpuDrmRetentionInit(aigpuDrmRetention* retention) {
  return driver::query(retention, [] {
    Retention p;
    return aigpuDrmRetention{p.bytes, p.entries, p.max_deltas, driver::image_limits(p.image)};
  });
}

aigpuResult aigpuDrmJournalCreate(const aigpuDrmRetention* retention, aigpuDrmJournal* journal) {
  return driver::object<Journal>(journal, [&] {
    Retention options;
    if (retention) {
      const auto& r = *retention;
      options = {r.bytes, r.entries, r.max_deltas, driver::limits(&r.image)};
    }
    return Journal(options);
  });
}

aigpuResult aigpuDrmJournalAppend(aigpuDrmJournal journal, aigpuDrmImage image,
                                 const uint64_t* expected, aigpuDrmRevision* revision) {
  return driver::query(revision, [&] {
    return describe(get<Journal>(journal)->append(*get<Checkpoint>(image), expected_revision(expected)));
  });
}

aigpuResult aigpuDrmJournalApply(aigpuDrmJournal journal, aigpuDrmDelta delta,
                                uint64_t expected, aigpuDrmRevision* revision) {
  return driver::query(revision, [&] {
    return describe(get<Journal>(journal)->append(*get<Delta>(delta), expected));
  });
}

aigpuResult aigpuDrmJournalCompact(aigpuDrmJournal journal, uint64_t revision) {
  return driver::call([&] { get<Journal>(journal)->compact(revision); });
}

aigpuResult aigpuDrmJournalRead(aigpuDrmJournal journal, uint64_t revision, aigpuDrmImage* image) {
  return driver::object<Checkpoint>(image, [&] { return get<Journal>(journal)->read(revision); });
}

aigpuResult aigpuDrmJournalLog(aigpuDrmJournal journal, aigpuDrmLog* log) {
  return driver::object<History>(log, [&] { return get<Journal>(journal)->history(); });
}

aigpuResult aigpuDrmLogGet(aigpuDrmLog log, aigpuDrmLogInfo* info) {
  return driver::query(info, [&] {
    auto h = get<History>(log);
    return aigpuDrmLogInfo{h->latest, h->retained_bytes, h->entries.size()};
  });
}

aigpuResult aigpuDrmLogAt(aigpuDrmLog log, size_t index, aigpuDrmRevision* revision) {
  return driver::query(revision, [&] { return describe(at(get<History>(log)->entries, index)); });
}

aigpuResult aigpuDrmJournalRecord(aigpuDrmJournal journal, uint64_t revision, aigpuDrmRecord* record) {
  return driver::object<ArchiveRecord>(record, [&] {
    return get<Journal>(journal)->export_record(revision);
  });
}

aigpuResult aigpuDrmRecordGet(aigpuDrmRecord record, aigpuDrmRevision* revision) {
  return driver::query(revision, [&] { return describe(get<ArchiveRecord>(record)->first); });
}

aigpuResult aigpuDrmRecordEncode(aigpuDrmRecord record, void* data, size_t capacity, size_t* bytes) {
  return driver::call([&] {
    auto owner = get<ArchiveRecord>(record);
    const auto& binary = owner->second;
    copy_bytes(binary.data(), binary.size(), data, capacity, bytes);
  });
}

aigpuResult aigpuDrmCommandCapture(aigpuDrmBridge bridge, aigpuDrmJournal journal, size_t count,
                                  const aigpuDrmBinding* bindings, const uint64_t* expected,
                                  aigpuCommand* command) {
  return driver::object<Command>(command, [&] {
    auto selected = driver::bindings(count, bindings);
    return get<Journal>(journal)->capture(*get<Bridge>(bridge), std::move(selected),
                                          expected_revision(expected));
  });
}

// SPDX-License-Identifier: Apache-2.0
#include "profile.hpp"

namespace aigpu::b2::capi {
namespace {

aigpuLatency latency(Latency sample) {
  return {sample.minimum_ns, sample.median_ns, sample.p95_ns, sample.p99_ns, sample.maximum_ns};
}

template <typename Groups, typename Key>
const TimelineStats& find_group(const Groups& groups, const Key& key) {
  auto found = groups.find(key);
  require(found != groups.end(), Code::out_of_range, "trace group not found");
  return found->second;
}

} // namespace

aigpuTimelineStats summary(const TimelineStats& stats) {
  return {stats.commands, stats.started, stats.succeeded, stats.failed, stats.skipped,
          stats.cancelled, stats.peak_concurrency, stats.first_queued_ns,
          stats.last_finished_ns, stats.elapsed_ns, stats.work_ns, stats.occupied_ns,
          stats.parallel_ns, stats.declared_read_bytes, stats.declared_write_bytes,
          stats.dependencies, stats.hazards, latency(stats.queue_wait),
          latency(stats.execution), latency(stats.response)};
}

class Trace final {
public:
  explicit Trace(std::vector<Profile> records) noexcept
      : records_(std::move(records)) {}

  const Timeline& view() {
    // Preserve the drained records if building the indexes runs out of
    // memory. call_once lets a later attempt retry the construction.
    std::call_once(build_, [&] {
      timeline_.emplace(records_);
      std::vector<Profile>().swap(records_);
    });
    return *timeline_;
  }

private:
  std::vector<Profile> records_;
  std::optional<Timeline> timeline_;
  std::once_flag build_;
};

template <> inline constexpr auto object_type<Trace> = aigpuObjectType(AIGPU_TYPE_TRACE);

} // namespace aigpu::b2::capi

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuContextTakeTrace(aigpuContext context, aigpuTrace* trace) {
  return invoke([&] {
    Output<Trace> result(trace);
    auto records = get<Context>(context)->take_traces();
    require(!records.empty(), Code::busy, "trace buffer is empty");
    result.emplace(std::move(records));
  });
}

aigpuResult aigpuTraceRecord(aigpuTrace trace, size_t position, aigpuProfile* record) {
  return invoke([&] {
    const auto owner = get<Trace>(trace);
    output(record) = profile(at(owner->view().records(), position));
  });
}

aigpuResult aigpuTraceStats(aigpuTrace trace, aigpuTimelineStats* stats) {
  return invoke([&] {
    output(stats) = summary(get<Trace>(trace)->view().total());
  });
}

aigpuResult aigpuTraceStreamStats(aigpuTrace trace, uint64_t stream, aigpuTimelineStats* stats) {
  return invoke([&] {
    const auto owner = get<Trace>(trace);
    output(stats) = summary(find_group(owner->view().by_stream(), stream));
  });
}

aigpuResult aigpuTraceWorkerStats(aigpuTrace trace, uint32_t worker, aigpuTimelineStats* stats) {
  return invoke([&] {
    const auto owner = get<Trace>(trace);
    output(stats) = summary(find_group(owner->view().by_worker(), worker));
  });
}

aigpuResult aigpuTraceKindStats(aigpuTrace trace, const char* kind, aigpuTimelineStats* stats) {
  return invoke([&] {
    const auto owner = get<Trace>(trace);
    const auto key = label(kind);
    const auto& groups = owner->view().by_kind();
    const auto found = std::find_if(groups.begin(), groups.end(), [&](const auto& group) {
      return key == name(group.first);
    });
    require(found != groups.end(), Code::out_of_range, "trace kind not found");
    output(stats) = summary(found->second);
  });
}

aigpuResult aigpuTraceLabelStats(aigpuTrace trace, const char* text, aigpuTimelineStats* stats) {
  return invoke([&] {
    const auto owner = get<Trace>(trace);
    output(stats) = summary(find_group(owner->view().by_label(), label(text)));
  });
}

aigpuResult aigpuTraceJson(aigpuTrace trace, char* destination, size_t capacity, size_t* bytes) {
  return invoke([&] {
    copy_text(get<Trace>(trace)->view().json(), destination, capacity, bytes);
  });
}

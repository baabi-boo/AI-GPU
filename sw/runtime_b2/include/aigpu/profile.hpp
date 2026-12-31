// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/runtime.hpp>

#include <map>

namespace aigpu::b2 {

/// Exact nearest-rank percentiles over a nonnegative nanosecond sample.
struct Latency {
  std::uint64_t minimum_ns = 0;
  std::uint64_t median_ns = 0;
  std::uint64_t p95_ns = 0;
  std::uint64_t p99_ns = 0;
  std::uint64_t maximum_ns = 0;
};

struct TimelineStats {
  std::size_t commands = 0;
  std::size_t started = 0;
  std::size_t succeeded = 0;
  std::size_t failed = 0;
  std::size_t skipped = 0;
  std::size_t cancelled = 0;
  std::size_t peak_concurrency = 0;
  std::uint64_t first_queued_ns = 0;
  std::uint64_t last_finished_ns = 0;
  std::uint64_t elapsed_ns = 0;
  std::uint64_t work_ns = 0;
  std::uint64_t occupied_ns = 0;
  std::uint64_t parallel_ns = 0;
  std::uint64_t declared_read_bytes = 0;
  std::uint64_t declared_write_bytes = 0;
  std::uint64_t dependencies = 0;
  std::uint64_t hazards = 0;
  Latency queue_wait;
  Latency execution;
  Latency response;
};

/// Validated completed profiles from one context. Missing admissions are permitted.
class Timeline final {
public:
  explicit Timeline(std::vector<Profile> records);
  std::uint64_t context() const noexcept;
  const std::vector<Profile>& records() const noexcept;
  const TimelineStats& total() const noexcept;
  const std::map<std::uint64_t, TimelineStats>& by_stream() const noexcept;
  const std::map<std::uint32_t, TimelineStats>& by_worker() const noexcept;
  const std::map<Kind, TimelineStats>& by_kind() const noexcept;
  const std::map<std::string, TimelineStats>& by_label() const noexcept;

  /// Emit the host trace with raw label bytes preserved as lowercase hex.
  std::string json() const;

private:
  std::uint64_t context_ = 0;
  std::vector<Profile> records_;
  TimelineStats total_;
  std::map<std::uint64_t, TimelineStats> streams_;
  std::map<std::uint32_t, TimelineStats> workers_;
  std::map<Kind, TimelineStats> kinds_;
  std::map<std::string, TimelineStats> labels_;
};

} // namespace aigpu::b2

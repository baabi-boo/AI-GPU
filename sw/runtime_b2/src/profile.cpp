// SPDX-License-Identifier: Apache-2.0
#include <aigpu/profile.hpp>
#include "internal.hpp"

#include <array>
#include <locale>
#include <sstream>

namespace aigpu::b2 {

namespace {

using detail::require;
using Tick = std::uint64_t;
using Jobs = std::vector<const Profile*>;

Tick add(Tick sum, Tick value) {
  require(sum <= std::numeric_limits<Tick>::max() - value,
          Code::out_of_range, "trace counter overflow");
  return sum + value;
}

const char* priority_name(Priority priority) {
  switch (priority) {
  case Priority::low:
    return "low";
  case Priority::normal:
    return "normal";
  case Priority::high:
    return "high";
  }
  detail::fail(Code::malformed_data, "unknown command priority");
}

bool terminal(Code code) {
  return std::string_view(name(code)) != "unknown" && code != Code::pending
      && code != Code::timeout && code != Code::would_deadlock;
}

void validate_result(const Profile& record) {
  const auto& completion = record.completion;
  const auto status = completion.status;
  require(status != Code::pending, Code::busy, "unfinished profile");
  require(terminal(status) && terminal(completion.cause), Code::malformed_data,
          "invalid terminal status");
  if (status == Code::success) {
    require(completion.cause == Code::success && completion.origin == 0,
            Code::malformed_data, "successful job has error origin");
  } else if (status == Code::dependency_failed) {
    require(completion.origin && completion.origin < record.job
            && completion.cause != Code::dependency_failed && completion.cause != Code::success
            && record.dependency_count != 0,
            Code::malformed_data, "invalid dependency origin");
  } else {
    require(completion.origin == record.job && completion.cause == status,
            Code::malformed_data, "failure has conflicting origin");
  }
  const bool suppressed = status == Code::cancelled
                       || (status == Code::dependency_failed && record.kind != Kind::retire);
  require(suppressed == (record.start_ns == 0) && suppressed == (record.worker == 0),
          Code::malformed_data, "worker assignment conflicts with completion");
  require(record.worker <= 64 && record.queued_ns <= record.finish_ns,
          Code::malformed_data, "invalid worker or finish timestamp");
  if (!suppressed) {
    require(record.queued_ns <= record.start_ns && record.start_ns <= record.finish_ns,
            Code::malformed_data, "invalid execution interval");
  }
}

void validate_records(const std::vector<Profile>& records) {
  const auto context = records.front().context;
  require(context != 0, Code::malformed_data, "missing trace context");
  Tick previous_job = 0;
  Tick previous_time = 0;
  for (const auto& record : records) {
    require(record.context == context, Code::wrong_context, "mixed trace contexts");
    require(record.job > previous_job && record.stream > 0,
            Code::malformed_data, "missing or duplicate command identity");
    require(record.queued_ns >= previous_time, Code::malformed_data, "inverted admission order");
    require(!record.label.empty() && record.label.size() <= 256
            && record.label.find('\0') == std::string::npos,
            Code::malformed_data, "invalid trace label");
    require(std::string_view(name(record.kind)) != "unknown", Code::malformed_data, "unknown command kind");
    priority_name(record.priority);
    validate_result(record);
    if (record.completion.status == Code::dependency_failed) {
      const auto origin = record.completion.origin;
      const auto found = std::lower_bound(records.begin(), records.end(), origin,
                                          [](const Profile& profile, Tick id) {
        return profile.job < id;
      });
      if (found != records.end() && found->job == origin) {
        require(found->completion.status == record.completion.cause
                && found->finish_ns <= record.finish_ns,
                Code::malformed_data, "dependency result disagrees with origin");
      }
    }
    previous_job = record.job;
    previous_time = record.queued_ns;
  }
}

Latency latency(std::vector<Tick>& values) {
  if (values.empty()) {
    return {};
  }
  std::sort(values.begin(), values.end());
  auto percentile = [&](std::size_t percent) {
    const auto tail = values.size() % 100;
    const auto rank = values.size() / 100 * percent + (tail * percent + 99) / 100;
    return values[rank - 1];
  };
  return {values.front(), percentile(50), percentile(95), percentile(99), values.back()};
}

struct Edge {
  Tick time;
  bool start;
};

void occupancy(std::vector<Edge>& edges, TimelineStats& stats) {
  // Finish edges go first at a shared timestamp so adjacent intervals do not overlap.
  std::sort(edges.begin(), edges.end(), [](Edge a, Edge b) {
    return a.time < b.time || (a.time == b.time && a.start < b.start);
  });
  std::size_t running = 0;
  auto previous = stats.first_queued_ns;
  for (const auto& edge : edges) {
    const auto duration = edge.time - previous;
    if (running > 0) {
      stats.occupied_ns += duration;
    }
    if (running > 1) {
      stats.parallel_ns += duration;
    }
    if (edge.start) {
      ++running;
      stats.peak_concurrency = std::max(stats.peak_concurrency, running);
    } else {
      --running;
    }
    previous = edge.time;
  }
}

TimelineStats summarize(const Jobs& jobs) {
  TimelineStats result;
  result.commands = jobs.size();
  result.first_queued_ns = jobs.front()->queued_ns;
  std::vector<Edge> edges;
  std::vector<Tick> queue;
  std::vector<Tick> execution;
  std::vector<Tick> response;
  for (const auto* job : jobs) {
    result.last_finished_ns = std::max(result.last_finished_ns, job->finish_ns);
    switch (job->completion.status) {
    case Code::success:
      ++result.succeeded;
      break;
    case Code::dependency_failed:
      ++result.skipped;
      break;
    case Code::cancelled:
      ++result.cancelled;
      break;
    default:
      ++result.failed;
      break;
    }
    result.declared_read_bytes = add(result.declared_read_bytes, job->bytes_read);
    result.declared_write_bytes = add(result.declared_write_bytes, job->bytes_written);
    result.dependencies = add(result.dependencies, job->dependency_count);
    result.hazards = add(result.hazards, job->hazards);
    response.push_back(job->finish_ns - job->queued_ns);
    if (job->start_ns) {
      ++result.started;
      const auto duration = job->finish_ns - job->start_ns;
      queue.push_back(job->start_ns - job->queued_ns);
      execution.push_back(duration);
      result.work_ns = add(result.work_ns, duration);
      if (duration != 0) {
        edges.push_back({job->start_ns, true});
        edges.push_back({job->finish_ns, false});
      }
    }
  }
  result.elapsed_ns = result.last_finished_ns - result.first_queued_ns;
  result.queue_wait = latency(queue);
  result.execution = latency(execution);
  result.response = latency(response);
  occupancy(edges, result);
  return result;
}

template <typename Key>
void summarize_groups(const std::map<Key, Jobs>& groups, std::map<Key, TimelineStats>& result) {
  for (const auto& group : groups) {
    result.emplace(group.first, summarize(group.second));
  }
}

std::string hex(const std::string& bytes) {
  constexpr char digits[] = "0123456789abcdef";
  std::string result;
  result.reserve(bytes.size() * 2);
  for (unsigned char byte : bytes) {
    result.push_back(digits[byte >> 4]);
    result.push_back(digits[byte & 15]);
  }
  return result;
}

void write_record(std::ostream& out, const Profile& record) {
  out << "{\"job\":" << record.job
      << ",\"stream\":" << record.stream
      << ",\"worker\":" << record.worker
      << ",\"kind\":\"" << name(record.kind)
      << "\",\"priority\":\"" << priority_name(record.priority)
      << "\",\"label_hex\":\"" << hex(record.label)
      << "\",\"queued_ns\":" << record.queued_ns
      << ",\"start_ns\":" << record.start_ns
      << ",\"finish_ns\":" << record.finish_ns
      << ",\"bytes_read\":" << record.bytes_read
      << ",\"bytes_written\":" << record.bytes_written
      << ",\"dependencies\":" << record.dependency_count
      << ",\"hazards\":" << record.hazards
      << ",\"status\":\"" << name(record.completion.status)
      << "\",\"cause\":\"" << name(record.completion.cause)
      << "\",\"origin\":" << record.completion.origin << '}';
}

} // namespace

Timeline::Timeline(std::vector<Profile> records)
    : records_(std::move(records)) {
  require(!records_.empty(), Code::invalid_argument, "empty host timeline");
  std::sort(records_.begin(), records_.end(), [](const Profile& a, const Profile& b) {
    return a.job < b.job;
  });
  validate_records(records_);
  context_ = records_.front().context;
  Jobs all;
  std::map<std::uint64_t, Jobs> streams;
  std::map<std::uint32_t, Jobs> workers;
  std::map<Kind, Jobs> kinds;
  std::map<std::string, Jobs> labels;
  for (const auto& job : records_) {
    all.push_back(&job);
    auto& lane = streams[job.stream];
    require(lane.empty() || lane.front()->priority == job.priority,
            Code::malformed_data, "conflicting stream priorities");
    lane.push_back(&job);
    if (job.worker != 0) {
      workers[job.worker].push_back(&job);
    }
    kinds[job.kind].push_back(&job);
    labels[job.label].push_back(&job);
  }
  total_ = summarize(all);
  summarize_groups(streams, streams_);
  summarize_groups(workers, workers_);
  summarize_groups(kinds, kinds_);
  summarize_groups(labels, labels_);
  for (const auto& worker : workers_) {
    require(worker.second.peak_concurrency <= 1,
            Code::malformed_data, "overlapping intervals assigned to one worker");
  }
}

std::uint64_t Timeline::context() const noexcept {
  return context_;
}

const std::vector<Profile>& Timeline::records() const noexcept {
  return records_;
}

const TimelineStats& Timeline::total() const noexcept {
  return total_;
}

const std::map<std::uint64_t, TimelineStats>& Timeline::by_stream() const noexcept {
  return streams_;
}

const std::map<std::uint32_t, TimelineStats>& Timeline::by_worker() const noexcept {
  return workers_;
}

const std::map<Kind, TimelineStats>& Timeline::by_kind() const noexcept {
  return kinds_;
}

const std::map<std::string, TimelineStats>& Timeline::by_label() const noexcept {
  return labels_;
}

std::string Timeline::json() const {
  std::ostringstream output;
  output.exceptions(std::ios::badbit | std::ios::failbit);
  output.imbue(std::locale::classic());
  output << "{\"schema\":\"aigpu.b2.host-trace.v1\",\"clock\":\"host_steady_ns\","
         << "\"context\":" << context_ << ",\"jobs\":[";
  bool first = true;
  for (const auto& record : records_) {
    if (!first) {
      output << ',';
    }
    write_record(output, record);
    first = false;
  }
  output << "]}\n";
  return output.str();
}

} // namespace aigpu::b2

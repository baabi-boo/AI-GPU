// SPDX-License-Identifier: Apache-2.0
#include "connection.hpp"

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

namespace {

static_assert(ordinal(transport::Stop::complete, transport::Stop::worker_failure,
                      transport::Stop::timeout, transport::Stop::cancelled));
static_assert(ordinal(AIGPU_CCL_COMPLETE, AIGPU_CCL_WORKER_FAILURE,
                      AIGPU_CCL_JOB_TIMEOUT, AIGPU_CCL_CANCELLED));

std::string field(const char* text, std::size_t& remaining) {
  require(text != nullptr, Code::invalid_argument, "missing collective worker argument");
  const auto length = ::strnlen(text, remaining);
  require(length < remaining, Code::resource_limit, "collective worker exceeds argument byte limit");
  remaining -= length + 1;
  return {text, length};
}

transport::Worker worker(const aigpuCclWorker& item) {
  require(item.argument_count <= AIGPU_CCL_MAX_WORKER_ARGS, Code::resource_limit,
          "too many collective worker arguments");
  array(item.arguments, item.argument_count);
  std::size_t remaining = AIGPU_CCL_MAX_WORKER_BYTES;
  transport::Worker result;
  result.executable = field(item.executable, remaining);
  require(!result.executable.empty() && result.executable.front() == '/', Code::invalid_argument,
          "worker executable must use an absolute path");
  if (item.directory) {
    result.directory = field(item.directory, remaining);
    require(!result.directory.empty(), Code::invalid_argument, "empty worker directory");
  }
  result.arguments.reserve(item.argument_count);
  for (std::size_t index = 0; index < item.argument_count; ++index) {
    result.arguments.push_back(field(item.arguments[index], remaining));
  }
  return result;
}

std::chrono::milliseconds duration(std::uint64_t milliseconds) {
  require(milliseconds <= AIGPU_CCL_MAX_TIMEOUT_MS, Code::invalid_argument,
          "invalid collective job wait interval");
  return std::chrono::milliseconds(milliseconds);
}

} // namespace

aigpuCclStatus aigpuCclLaunch(uint64_t epoch, const aigpuCclWorker* workers, size_t count,
                              size_t socket_bytes, aigpuCclJob* job) {
  return protect([&] {
    auto& output = required(job);
    require(count && count <= max_ranks, Code::invalid_rank, "invalid collective worker count");
    array(workers, count);
    std::vector<transport::Worker> entries;
    entries.reserve(count);
    for (std::size_t index = 0; index < count; ++index) {
      entries.push_back(worker(workers[index]));
    }
    auto group = transport::Job::launch(epoch, entries, socket_bytes);
    output = publish(std::make_shared<transport::Job>(std::move(group)));
  });
}

aigpuCclStatus aigpuCclJoin(const char* startup, const aigpuCclLimits* options, aigpuCclComm* comm) {
  return protect([&] {
    auto& output = required(comm);
    require(startup != nullptr, Code::invalid_argument, "missing collective worker bootstrap");
    const std::string_view argument(startup, ::strnlen(startup, 2049));
    output = publish(transport::Job::join(argument, limits(options)));
  });
}

aigpuCclStatus aigpuCclCancelJob(aigpuCclJob job) {
  return protect([&] { lookup<Workers>(job)->cancel(); });
}

aigpuCclStatus aigpuCclWaitJob(aigpuCclJob job, uint64_t timeout_ms, uint64_t grace_ms,
                               aigpuCclJobReport* result) {
  return protect([&] {
    auto& output = required(result);
    const auto group = lookup<Workers>(job);
    const auto summary = group->wait(duration(timeout_ms), duration(grace_ms));
    aigpuCclJobReport record{};
    record.reason = static_cast<aigpuCclStop>(summary.reason);
    record.size = static_cast<Rank>(summary.workers.size());
    record.elapsed_ns = summary.elapsed_ns;
    for (const auto& item : summary.workers) {
      record.workers[item.rank] = {item.rank, item.pid, item.code, item.signal};
    }
    output = record;
  });
}

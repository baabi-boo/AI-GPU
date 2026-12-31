// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/channel.hpp>
#include "../src/common.hpp"

#include <condition_variable>
#include <deque>
#include <mutex>
#include <thread>

namespace aigpu::ccl::resident {
namespace {

using ccl::detail::require;

struct Submission {
  Prepared prepared;
  native::Buffer input;
  transport::Call call;
  native::WaitList after;
  std::promise<Result> completion;
};

void validate(const transport::Communicator& comm, const Submission& job) {
  const auto plan = job.prepared.plan();
  require(plan.rank() == comm.rank() && plan.program().tensor().layout().ranks() == comm.size(),
          Code::invalid_rank, "progress channel belongs to a different rank");
  require(plan.workspace().input == job.input.size(), Code::invalid_shape,
          "progress channel input size mismatch");
  require(job.call.timeout.count() > 0 && job.call.timeout <= std::chrono::hours(24),
          Code::invalid_argument, "invalid queued collective deadline");
  if (job.input.size()) {
    require(job.input.device().handle() == job.prepared.queue().device().handle(),
            Code::invalid_argument, "progress channel input belongs to a different device");
  }
  for (const auto& dependency : job.after) {
    dependency.handle();
  }
}

enum class Stop {
  drain,
  abort,
  abandon
};

} // namespace

Pending::Pending(std::uint64_t id, std::shared_future<Result> completion)
    : id_(id)
    , completion_(std::move(completion)) {}

std::uint64_t Pending::id() const {
  require(completion_.valid(), Code::invalid_argument, "empty pending collective");
  return id_;
}

bool Pending::ready() const {
  return wait_for(std::chrono::milliseconds::zero());
}

bool Pending::wait_for(std::chrono::milliseconds timeout) const {
  require(completion_.valid(), Code::invalid_argument, "empty pending collective");
  require(timeout.count() >= 0 && timeout <= std::chrono::hours(24), Code::invalid_argument,
          "invalid pending collective wait");
  return completion_.wait_for(timeout) == std::future_status::ready;
}

Result Pending::get() const {
  require(completion_.valid(), Code::invalid_argument, "empty pending collective");
  return completion_.get();
}

struct Channel::State {
  State(transport::Communicator session, ChannelLimits bounds)
      : comm(std::move(session))
      , limits(bounds)
      , skipped(std::make_exception_ptr(Error(Code::aborted, "collective skipped after channel abort"))) {
    require(limits.operations && limits.input_bytes, Code::invalid_argument,
            "progress channel must allow at least one input and one operation");
    const auto progress = comm.progress();
    require(!progress.aborted, Code::aborted, "cannot open an aborted collective channel");
    require(!progress.active, Code::invalid_order, "collective channel already active");
    worker = std::thread([this] { process(); });
  }

  ~State() {
    stop(Stop::abandon);
    join();
  }

  std::uint64_t admit(std::unique_ptr<Submission> entry) {
    std::lock_guard<std::mutex> hold(mutex);
    require(!stats.aborted, Code::aborted, "progress channel aborted");
    require(stats.accepting, Code::invalid_order, "progress channel closed");
    require(stats.accepted != UINT64_MAX, Code::resource_limit, "submission number exhausted");
    const auto bytes = entry->input.size();
    const auto events = entry->after.size();
    require(stats.pending < limits.operations, Code::resource_limit,
            "too many pending collectives");
    require(bytes <= limits.input_bytes - stats.input_bytes, Code::resource_limit,
            "pending collective input budget exceeded");
    require(events <= limits.dependencies - stats.dependencies, Code::resource_limit,
            "pending collective dependency budget exceeded");
    requests.push_back(std::move(entry));
    ++stats.accepted;
    ++stats.pending;
    stats.input_bytes += bytes;
    stats.dependencies += events;
    stats.peak_pending = std::max(stats.peak_pending, stats.pending);
    stats.peak_input_bytes = std::max(stats.peak_input_bytes, stats.input_bytes);
    stats.peak_dependencies = std::max(stats.peak_dependencies, stats.dependencies);
    wake.notify_one();
    return stats.accepted;
  }

  void stop(Stop mode) {
    bool interrupt = false;
    {
      std::lock_guard<std::mutex> hold(mutex);
      stats.accepting = false;
      if (mode == Stop::abort || (mode == Stop::abandon && stats.pending)) {
        interrupt = !stats.aborted;
        stats.aborted = true;
      }
    }
    if (interrupt) {
      comm.abort();
    }
    wake.notify_one();
  }

  void join() {
    std::lock_guard<std::mutex> hold(joiner);
    if (worker.joinable()) {
      worker.join();
    }
  }

  void process() {
    for (;;) {
      std::unique_ptr<Submission> request;
      bool skip;
      {
        std::unique_lock<std::mutex> hold(mutex);
        wake.wait(hold, [this] { return !requests.empty() || !stats.accepting; });
        if (requests.empty()) {
          return;
        }
        request = std::move(requests.front());
        requests.pop_front();
        skip = stats.aborted;
        stats.active = !skip;
      }
      const auto bytes = request->input.size();
      const auto events = request->after.size();
      std::optional<Result> result;
      std::exception_ptr failure;
      if (!skip) {
        try {
          result.emplace(request->prepared.run(comm, std::move(request->input),
                                               request->call, request->after));
        } catch (...) {
          failure = std::current_exception();
          // A failure before entering drive() also skips a rank. Wake
          // peers immediately and prevent later calls from overtaking it.
          comm.abort();
        }
      }
      auto completion = std::move(request->completion);
      request.reset();
      // Publish completion and release admission capacity together. A
      // caller awakened by get() can immediately submit the next entry.
      std::lock_guard<std::mutex> hold(mutex);
      --stats.pending;
      stats.input_bytes -= bytes;
      stats.dependencies -= events;
      stats.active = false;
      if (skip) {
        ++stats.skipped;
        completion.set_exception(skipped);
      } else if (failure) {
        stats.accepting = false;
        stats.aborted = true;
        ++stats.failed;
        completion.set_exception(failure);
      } else {
        ++stats.completed;
        completion.set_value(std::move(*result));
      }
    }
  }

  const transport::Communicator comm;
  const ChannelLimits limits;
  const std::exception_ptr skipped;
  std::mutex mutex;
  std::mutex joiner;
  std::condition_variable wake;
  ChannelStats stats;
  std::deque<std::unique_ptr<Submission>> requests;
  std::thread worker;
};

Channel::Channel(transport::Communicator comm, ChannelLimits limits)
    : state_(std::make_unique<State>(std::move(comm), limits)) {}

Channel::Channel(Channel&&) noexcept = default;
Channel& Channel::operator=(Channel&&) noexcept = default;
Channel::~Channel() = default;

Channel::State& Channel::checked() const {
  require(state_ != nullptr, Code::invalid_argument, "empty progress channel");
  return *state_;
}

Pending Channel::submit(Prepared prepared, native::Buffer input, transport::Call call,
                        native::WaitList after) const {
  auto& state = checked();
  auto entry = std::make_unique<Submission>(Submission{
    std::move(prepared), std::move(input), call, std::move(after), {}
  });
  validate(state.comm, *entry);
  auto result = entry->completion.get_future().share();
  const auto id = state.admit(std::move(entry));
  return Pending(id, std::move(result));
}

ChannelStats Channel::stats() const {
  auto& state = checked();
  std::lock_guard<std::mutex> hold(state.mutex);
  return state.stats;
}

void Channel::close() const {
  auto& state = checked();
  state.stop(Stop::drain);
  state.join();
}

void Channel::abort() const {
  checked().stop(Stop::abort);
}

} // namespace aigpu::ccl::resident

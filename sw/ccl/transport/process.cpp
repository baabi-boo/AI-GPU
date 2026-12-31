// SPDX-License-Identifier: Apache-2.0
#include "worker.hpp"

#include <cerrno>
#include <climits>
#include <csignal>
#include <optional>
#include <poll.h>
#include <sys/eventfd.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

namespace aigpu::ccl::transport {
namespace {

using detail::require;
using internal::Child;
using internal::Clock;
using internal::Descriptor;
using internal::system_error;
using Milliseconds = std::chrono::milliseconds;

void require_reaping() {
  struct sigaction action{};
  if (::sigaction(SIGCHLD, nullptr, &action) < 0) {
    system_error("query child reaping mode", errno);
  }
  require(action.sa_handler == SIG_DFL && !(action.sa_flags & SA_NOCLDWAIT),
          Code::invalid_argument, "collective launcher requires default child reaping");
}

Descriptor cancellation() {
  int fd = ::eventfd(0, EFD_CLOEXEC | EFD_NONBLOCK);
  if (fd < 0) {
    system_error("create worker cancellation event", errno);
  }
  return Descriptor(fd);
}

int send_signal(const Child& child, int signal) noexcept {
  int error;
  do {
    const auto fd = child.notifications.get();
    // A failed pidfd_open can leave the most recent child registered
    // only by PID. Its parent owns the unreaped child during unwind.
    const auto rc = fd >= 0 ? ::syscall(SYS_pidfd_send_signal, fd, signal, nullptr, 0)
                            : ::kill(child.result.pid, signal);
    error = rc < 0 ? errno : 0;
  } while (error == EINTR);
  return error == ESRCH ? 0 : error;
}

bool reap(Child& child, bool blocking) {
  int status = 0;
  for (;;) {
    const auto rc = ::waitpid(child.result.pid, &status, blocking ? 0 : WNOHANG);
    if (rc > 0) {
      if (WIFEXITED(status)) {
        child.result.code = WEXITSTATUS(status);
      } else if (WIFSIGNALED(status)) {
        child.result.signal = WTERMSIG(status);
      } else {
        continue;
      }
      child.active = false;
      child.notifications = Descriptor();
      return true;
    }
    if (!rc) {
      return false;
    }
    if (errno != EINTR) {
      system_error("reap collective worker", errno);
    }
  }
}

int remaining(Clock::time_point deadline) {
  const auto ms = std::chrono::ceil<Milliseconds>(deadline - Clock::now()).count();
  if (ms <= 0) {
    return 0;
  }
  return ms > INT_MAX ? INT_MAX : static_cast<int>(ms);
}

} // namespace

bool Exit::success() const noexcept {
  return code == 0 && signal == 0;
}

bool JobReport::success() const noexcept {
  return reason == Stop::complete && !workers.empty()
      && std::all_of(workers.begin(), workers.end(), [](const Exit& status) {
           return status.success();
         });
}

struct Job::State {
  explicit State(std::size_t size)
      : started(Clock::now())
      , cancel(cancellation())
      , children(size) {}

  ~State() {
    // Also covers partial launch, including an exception just after
    // posix_spawn succeeded and before its pidfd could be acquired.
    for (const auto& child : children) {
      if (child.active) {
        send_signal(child, SIGKILL);
      }
    }
    for (auto& child : children) {
      if (child.active) {
        int status;
        while (::waitpid(child.result.pid, &status, 0) < 0 && errno == EINTR) {
        }
      }
    }
  }

  void signal_all(int signal) {
    for (const auto& child : children) {
      if (child.active) {
        const auto error = send_signal(child, signal);
        if (error) {
          system_error("interrupt collective worker", error);
        }
      }
    }
  }

  JobReport finish(Stop reason) {
    JobReport report{reason, {}, 0};
    report.workers.reserve(children.size());
    for (auto& child : children) {
      if (child.active) {
        reap(child, true);
      }
      report.workers.push_back(child.result);
    }
    const auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - started);
    report.elapsed_ns = static_cast<std::uint64_t>(elapsed.count());
    final.emplace(std::move(report));
    return *final;
  }

  JobReport wait(Milliseconds timeout, Milliseconds grace) {
    std::unique_lock<std::mutex> ownership(waiter, std::try_to_lock);
    require(ownership.owns_lock(), Code::invalid_order, "another caller is waiting on the job");
    if (final) {
      return *final;
    }
    auto deadline = Clock::now() + timeout;
    auto reason = Stop::complete;
    std::vector<pollfd> events(children.size() + 1);
    for (;;) {
      const bool stopping = reason != Stop::complete;
      events.back() = {stopping ? -1 : cancel.get(), POLLIN, 0};
      bool active = false;
      for (std::size_t index = 0; index < children.size(); ++index) {
        const auto& child = children[index];
        active = active || child.active;
        events[index] = {child.notifications.get(), POLLIN, 0};
      }
      if (!active) {
        return finish(reason);
      }
      int status = ::poll(events.data(), events.size(), remaining(deadline));
      if (status < 0) {
        if (errno != EINTR) {
          system_error("poll collective workers", errno);
        }
        if (Clock::now() < deadline) {
          continue;
        }
        // Repeated signals cannot indefinitely postpone escalation.
        for (auto& event : events) {
          event.revents = 0;
        }
        status = 0;
      }
      for (std::size_t index = 0; index < children.size(); ++index) {
        if (!events[index].revents) {
          continue;
        }
        require(!(events[index].revents & POLLNVAL), Code::transport_error,
                "collective worker descriptor closed unexpectedly");
        auto& child = children[index];
        if (reap(child, false) && !child.result.success() && reason == Stop::complete) {
          reason = Stop::worker_failure;
        }
      }
      if (stopping) {
        if (Clock::now() >= deadline) {
          signal_all(SIGKILL);
          return finish(reason);
        }
        continue;
      }
      if (events.back().revents) {
        reason = Stop::cancelled;
      }
      if (!status && Clock::now() >= deadline) {
        reason = Stop::timeout;
      }
      if (reason != Stop::complete) {
        signal_all(SIGTERM);
        deadline = Clock::now() + grace;
      }
    }
  }

  const Clock::time_point started;
  const Descriptor cancel;
  std::vector<Child> children;
  std::mutex waiter;
  std::optional<JobReport> final;
};

Job::Job(std::unique_ptr<State> state)
    : state_(std::move(state)) {}

Job::Job(Job&&) noexcept = default;
Job& Job::operator=(Job&&) noexcept = default;
Job::~Job() = default;

Job Job::launch(std::uint64_t epoch, const std::vector<Worker>& workers, std::size_t socket_bytes) {
  require(!workers.empty() && workers.size() <= max_ranks, Code::invalid_rank,
          "invalid collective worker count");
  require(epoch != 0, Code::invalid_argument, "collective epoch must be nonzero");
  for (const auto& worker : workers) {
    internal::validate(worker);
  }
  require_reaping();
  auto state = std::make_unique<State>(workers.size());
  auto mesh = Mesh::create(static_cast<Rank>(workers.size()), socket_bytes);
  for (Rank rank = 0; rank < workers.size(); ++rank) {
    internal::start(state->children[rank], workers[rank], rank, epoch, mesh.descriptors(rank));
  }
  return Job(std::move(state));
}

Rank Job::size() const noexcept {
  return state_ ? static_cast<Rank>(state_->children.size()) : 0;
}

void Job::cancel() const {
  require(state_ != nullptr, Code::invalid_argument, "empty worker job");
  const std::uint64_t value = 1;
  while (::write(state_->cancel.get(), &value, sizeof(value)) < 0) {
    if (errno == EAGAIN) {
      return;
    }
    if (errno != EINTR) {
      system_error("cancel collective job", errno);
    }
  }
}

JobReport Job::wait(Milliseconds timeout, Milliseconds grace) {
  require(state_ != nullptr, Code::invalid_argument, "empty worker job");
  require(timeout >= Milliseconds::zero() && timeout <= std::chrono::hours(24)
          && grace >= Milliseconds::zero() && grace <= std::chrono::hours(24),
          Code::invalid_argument, "invalid collective worker deadline");
  return state_->wait(timeout, grace);
}

} // namespace aigpu::ccl::transport

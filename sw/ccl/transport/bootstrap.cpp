// SPDX-License-Identifier: Apache-2.0
#include "worker.hpp"

#include <cerrno>
#include <charconv>
#include <fcntl.h>
#include <spawn.h>
#include <sys/syscall.h>
#include <unistd.h>

namespace aigpu::ccl::transport::internal {
namespace {

constexpr std::string_view argument_prefix = "--aigpu-ccl-v1=";

void spawn_check(int code, const char* description) {
  if (code) {
    system_error(description, code);
  }
}

class Actions final {
public:
  Actions() {
    spawn_check(::posix_spawn_file_actions_init(&actions_), "initialize worker actions");
  }

  Actions(const Actions&) = delete;
  Actions& operator=(const Actions&) = delete;

  ~Actions() {
    ::posix_spawn_file_actions_destroy(&actions_);
  }

  void directory(const std::string& path) {
    if (!path.empty()) {
      spawn_check(::posix_spawn_file_actions_addchdir_np(&actions_, path.c_str()),
                  "set worker directory");
    }
  }

  int pass(int fd) {
    // Reserve a distinct child descriptor without modifying any file
    // flags in the launching process. Only these duplicates survive exec.
    const auto reserved = ::fcntl(fd, F_DUPFD_CLOEXEC, 3);
    if (reserved < 0) {
      system_error("reserve worker descriptor", errno);
    }
    Descriptor guard(reserved);
    spawn_check(::posix_spawn_file_actions_adddup2(&actions_, fd, reserved),
                "assign worker descriptor");
    reserved_.push_back(std::move(guard));
    return reserved;
  }

  void launch(Child& child, Rank rank, std::vector<std::string>& arguments) const {
    std::vector<char*> argv;
    argv.reserve(arguments.size() + 1);
    for (auto& field : arguments) {
      argv.push_back(field.data());
    }
    argv.push_back(nullptr);
    pid_t pid = -1;
    spawn_check(::posix_spawn(&pid, argv.front(), &actions_, nullptr, argv.data(), environ),
                "launch collective worker");
    child.result = {rank, pid, -1, 0};
    child.active = true;
    const int fd = static_cast<int>(::syscall(SYS_pidfd_open, pid, 0));
    if (fd < 0) {
      system_error("open worker process descriptor", errno);
    }
    child.notifications = Descriptor(fd);
  }

private:
  posix_spawn_file_actions_t actions_{};
  Row reserved_;
};

template <typename T>
T number(std::string_view text) {
  T value{};
  require(!text.empty() && text.front() >= '0' && text.front() <= '9',
          Code::invalid_argument, "missing worker startup number");
  const auto end = text.data() + text.size();
  const auto parsed = std::from_chars(text.data(), end, value);
  require(parsed.ptr == end && parsed.ec == std::errc{},
          Code::invalid_argument, "invalid worker startup number");
  return value;
}

std::string_view next_field(std::string_view& text, char separator) {
  const auto end = text.find(separator);
  require(end != std::string_view::npos && end != 0, Code::invalid_argument,
          "truncated collective worker argument");
  auto first = text.substr(0, end);
  text.remove_prefix(end + 1);
  return first;
}

} // namespace

void validate(const Worker& worker) {
  const auto clean = [](const std::string& field) {
    return field.find('\0') == std::string::npos;
  };
  require(!worker.executable.empty() && clean(worker.executable) && clean(worker.directory),
          Code::invalid_argument, "invalid worker executable or directory");
  require(std::all_of(worker.arguments.begin(), worker.arguments.end(), clean),
          Code::invalid_argument, "worker argument contains NUL");
}

void start(Child& child, const Worker& worker, Rank rank, std::uint64_t epoch,
           const std::vector<int>& sockets) {
  Actions actions;
  actions.directory(worker.directory);
  std::string fields(argument_prefix);
  fields += std::to_string(epoch) + ":" + std::to_string(rank) + ":";
  for (Rank peer = 0; peer < sockets.size(); ++peer) {
    if (peer) {
      fields.push_back(',');
    }
    if (peer == rank) {
      fields.push_back('x');
    } else {
      fields += std::to_string(actions.pass(sockets[peer]));
    }
  }
  std::vector<std::string> args{worker.executable};
  args.insert(args.end(), worker.arguments.begin(), worker.arguments.end());
  args.push_back(std::move(fields));
  actions.launch(child, rank, args);
}

Communicator attach_worker(std::string_view argument, Limits limits) {
  require(argument.size() <= 2048 && argument.substr(0, argument_prefix.size()) == argument_prefix,
          Code::invalid_argument, "invalid collective worker argument");
  argument.remove_prefix(argument_prefix.size());
  const auto epoch = number<std::uint64_t>(next_field(argument, ':'));
  const auto rank = number<Rank>(next_field(argument, ':'));
  std::vector<int> sockets;
  for (;;) {
    require(sockets.size() < max_ranks, Code::invalid_rank, "too many worker ranks");
    const bool last = argument.find(',') == std::string_view::npos;
    const auto field = last ? argument : next_field(argument, ',');
    if (field == "x") {
      sockets.push_back(-1);
    } else {
      auto descriptor = number<int>(field);
      require(descriptor >= 3, Code::invalid_argument, "worker descriptor overlaps stdio");
      sockets.push_back(descriptor);
    }
    if (last) {
      break;
    }
  }
  auto comm = Communicator::attach(rank, sockets, epoch, limits);
  for (const auto fd : sockets) {
    if (fd >= 0) {
      ::close(fd);
    }
  }
  return comm;
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Communicator Job::join(std::string_view argument, Limits limits) {
  return internal::attach_worker(argument, limits);
}

} // namespace aigpu::ccl::transport

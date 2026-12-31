// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/ccl/process.hpp>

#include <cerrno>
#include <csignal>
#include <filesystem>
#include <future>
#include <set>
#include <sys/wait.h>
#include <unistd.h>

namespace {

using namespace suite;
using namespace aigpu::ccl::transport;
using namespace std::chrono_literals;
namespace fs = std::filesystem;

constexpr const char* literal = "input $HOME ; with spaces";
constexpr std::uint64_t epoch = UINT64_C(0xbf1080000102a631);

Shape row(Rank rank, Rank size) {
  Shape result;
  for (Rank peer = 0; peer < size; ++peer) {
    result.push_back((rank * 3 + peer) % 5);
  }
  return result;
}

void compute(const Communicator& world) {
  const auto ranks = world.size();
  const auto rank = world.rank();
  CHECK(world.epoch() == epoch);
  auto graph = network(ranks);
  const auto sizes = world.counts(row(rank, ranks));
  CHECK(sizes.lengths.size() == ranks * ranks && sizes.report.sequence == 1);
  const auto all = TensorRequest::all_reduce(Type::f32, {3, 19});
  const auto exchange = TensorRequest::all_to_all_v(Type::i8, {0, 4}, 0, sizes.lengths);
  auto sequence = sizes.report.sequence;
  for (const auto algorithm : algorithms) {
    const auto reduce = TensorPlan::compile(graph, all, {algorithm, 48});
    auto encoded = encode(Type::f32, std::vector<float>(57, rank + 1));
    auto total = world.execute(reduce, {encoded.data(), encoded.size()}, {51, 20s});
    CHECK(total.global.combined_elements == (ranks - 1) * 57);
    CHECK(total.report.sequence == ++sequence);
    const auto expected = static_cast<float>(ranks * (ranks + 1) / 2);
    CHECK(decode(Type::f32, total.local.bytes) == std::vector<float>(57, expected));

    const auto transfer = TensorPlan::compile(graph, exchange, {algorithm, 13});
    Bytes send;
    Bytes receive;
    for (Rank peer = 0; peer < ranks; ++peer) {
      send.insert(send.end(), 4 * sizes.lengths[rank * ranks + peer], rank * 11 + peer);
      receive.insert(receive.end(), 4 * sizes.lengths[peer * ranks + rank], peer * 11 + rank);
    }
    CHECK(send.size() == transfer.input(rank).bytes());
    const auto result = world.execute(transfer, {send.data(), send.size()}, {52, 20s});
    CHECK(result.report.sequence == ++sequence);
    CHECK(result.local.bytes == receive);
  }
  CHECK(world.barrier({53, 20s}).sequence == ++sequence);
  auto split = world.split(epoch + 1, rank % 2, ranks - rank);
  CHECK(split.child && split.report.sequence == ++sequence);
  CHECK(split.members.at(split.child->rank()) == rank);
  auto ordered = split.child->lengths(rank);
  CHECK(ordered.lengths == Shape(split.members.begin(), split.members.end()));
  CHECK(world.barrier().sequence == ++sequence);
}

int worker(int argc, char** argv) {
  CHECK(argc == 5 && argv[3] == std::string(literal));
  auto world = Job::join(argv[4]);
  CHECK(world.rank() == std::stoul(argv[2]));
  const std::string mode(argv[1]);
  if (mode == "run") {
    compute(world);
    return 0;
  }
  if (mode == "fail") {
    return 42;
  }
  if (mode == "interrupt") {
    try {
      world.barrier({12, 3s});
    } catch (const Error& failure) {
      CHECK(failure.code() == Code::transport_error);
      return 17;
    }
    return 0;
  }
  CHECK(mode == "block");
  for (;;) {
    ::pause();
  }
}

std::vector<Worker> commands(const std::string& path, Rank ranks, const char* mode) {
  std::vector<Worker> workers;
  for (Rank rank = 0; rank < ranks; ++rank) {
    workers.push_back({path, {mode, std::to_string(rank), literal}, fs::current_path().string()});
  }
  return workers;
}

void no_children() {
  int status;
  CHECK(::waitpid(-1, &status, WNOHANG) == -1 && errno == ECHILD);
}

void successful(const std::string& path) {
  for (Rank ranks : {1u, 2u, 5u}) {
    auto job = Job::launch(epoch, commands(path, ranks, "run"), 1024);
    CHECK(job.size() == ranks);
    auto report = job.wait(45s);
    CHECK(report.success() && report.reason == Stop::complete && report.elapsed_ns != 0);
    CHECK(report.workers.size() == ranks);
    std::set<int> children;
    for (Rank rank = 0; rank < ranks; ++rank) {
      const auto& child = report.workers[rank];
      CHECK(child.rank == rank && child.success() && child.code == 0 && child.signal == 0);
      CHECK(child.pid > 0 && children.emplace(child.pid).second);
    }
    job.cancel();
    CHECK(job.wait(0ms).elapsed_ns == report.elapsed_ns);
    no_children();
  }
}

void failure(const std::string& path) {
  auto program = commands(path, 4, "block");
  program[1].arguments[0] = "fail";
  auto job = Job::launch(epoch, program);
  auto report = job.wait(15s);
  CHECK(!report.success() && report.reason == Stop::worker_failure);
  CHECK(report.workers[1].code == 42 && !report.workers[1].signal);
  for (Rank rank : {0u, 2u, 3u}) {
    CHECK(report.workers[rank].code == -1);
    CHECK(report.workers[rank].signal == SIGTERM || report.workers[rank].signal == SIGKILL);
  }
  no_children();

  auto broken = commands(path, 2, "interrupt");
  broken[1].arguments[0] = "fail";
  report = Job::launch(epoch + 1, broken).wait(15s);
  CHECK(report.reason == Stop::worker_failure);
  CHECK(!report.workers[0].success() && !report.workers[1].success());
  no_children();

  program[1].executable = path + ".missing-worker";
  FAILS(Code::transport_error, Job::launch(epoch, program));
  no_children();
  program[0].directory = path + ".missing-directory";
  FAILS(Code::transport_error, Job::launch(epoch, program));
  no_children();
}

void termination(const std::string& path) {
  auto program = commands(path, 2, "block");
  {
    auto live = Job::launch(epoch, program);
    auto result = std::async(std::launch::async, [&] { return live.wait(20s); });
    live.cancel();
    live.cancel();
    CHECK(result.get().reason == Stop::cancelled);
    no_children();
  }
  // Inherit a blocked SIGTERM so the launcher has to escalate after
  // grace, even if the child process has not yet reached main().
  sigset_t blocked;
  sigset_t saved;
  CHECK(::sigemptyset(&blocked) == 0 && ::sigaddset(&blocked, SIGTERM) == 0);
  CHECK(::pthread_sigmask(SIG_BLOCK, &blocked, &saved) == 0);
  auto job = Job::launch(epoch, program);
  CHECK(::pthread_sigmask(SIG_SETMASK, &saved, nullptr) == 0);
  auto report = job.wait(10ms, 15ms);
  CHECK(report.reason == Stop::timeout);
  for (const auto& status : report.workers) {
    CHECK(status.code == -1 && status.signal == SIGKILL);
  }
  no_children();
  {
    auto discarded = Job::launch(epoch, program);
    CHECK(discarded.size() == 2);
  }
  no_children();
}

void invalid(const std::string& path) {
  FAILS(Code::invalid_rank, Job::launch(epoch, {}));
  FAILS(Code::invalid_argument, Job::launch(0, commands(path, 1, "run")));
  FAILS(Code::invalid_argument, Job::launch(epoch, {{"", {}}}));
  FAILS(Code::invalid_argument, Job::launch(epoch, {{path, {std::string("a\0b", 3)}}}));
  for (auto argument : {"", "--aigpu-ccl-v1=", "--aigpu-ccl-v1=1:0:0",
                        "--aigpu-ccl-v1=1:0:x,", "--aigpu-ccl-v1=1:+1:x",
                        "--aigpu-ccl-v1=1:0:x,x", "--aigpu-ccl-v1=0:0:x",
                        "--aigpu-ccl-v1=1:0:x,999999999999999999999"}) {
    FAILS(Code::invalid_argument, Job::join(argument));
  }
  auto one = Job::join("--aigpu-ccl-v1=1:0:x");
  CHECK(one.size() == 1 && one.rank() == 0 && one.barrier().sequence == 1);
  auto job = Job::launch(epoch, commands(path, 1, "block"));
  auto moved = std::move(job);
  CHECK(job.size() == 0 && moved.size() == 1);
  FAILS(Code::invalid_argument, job.wait(0ms));
  FAILS(Code::invalid_argument, job.cancel());
  FAILS(Code::invalid_argument, moved.wait(-1ms));
  FAILS(Code::invalid_argument, moved.wait(1s, -1ms));
  moved.cancel();
  CHECK(moved.wait(1s).reason == Stop::cancelled);
}

} // namespace

int main(int argc, char** argv) {
  if (argc > 1) {
    return worker(argc, argv);
  }
  const auto path = fs::canonical(argv[0]).string();
  invalid(path);
  successful(path);
  failure(path);
  termination(path);
  successful(path);
  return suite::done("worker lifecycle");
}

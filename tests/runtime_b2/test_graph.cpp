// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"
#include <aigpu/graph.hpp>

#include <algorithm>
#include <array>
#include <atomic>
#include <cstring>
#include <numeric>
#include <random>
#include <thread>

using namespace std::chrono_literals;
using namespace aigpu::b2;

static void structural_errors() {
  Graph g;
  Node empty;
  CHECK(!empty.valid());
  THROWS(Code::invalid_handle, empty.index());
  THROWS(Code::invalid_argument, g.instantiate());
  auto x = g.add(Command::marker("first"));
  auto y = g.add(Command::marker("second"));
  auto z = g.add(Command::marker("third"), {x, y});
  auto other = Graph().add(Command::marker());
  CHECK(x.valid() && x.index() == 0 && y.index() == 1 && x != other);
  CHECK(g.command(y).label() == "second");
  CHECK(g.predecessors(z) == std::vector<Node>({x, y}));
  THROWS(Code::invalid_handle, g.connect(other, z));
  THROWS(Code::invalid_handle, g.add(Command::marker(), {other}));
  THROWS(Code::invalid_argument, g.connect(z, z));
  THROWS(Code::invalid_argument, g.connect(y, z));
  THROWS(Code::invalid_argument, g.add(Command::marker(), {x, x}));
  THROWS(Code::invalid_argument, g.disconnect(x, y));
  THROWS(Code::invalid_argument, g.instantiate({static_cast<HazardPolicy>(10), true}));
  CHECK(g.size() == 3);
  g.connect(y, x);
  g.connect(z, y);
  try {
    g.instantiate();
    CHECK(false);
  } catch (const Error& failure) {
    CHECK(failure.code() == Code::invalid_argument);
    CHECK(std::strstr(failure.what(), "cycle") != nullptr);
  }
  g.disconnect(z, y);
  auto executable = g.instantiate();
  auto info = executable.info();
  CHECK(info.generation == 1);
  CHECK(info.stats.nodes == 3 && info.stats.queue_slots == 3);
  CHECK(info.stats.declared_edges == 3 && info.stats.execution_edges == 2);
  CHECK(info.stats.max_level_width == 1 && info.stats.levels == 3);
  CHECK(info.roots == std::vector<Node>{y});
  CHECK(info.sinks == std::vector<Node>{z});
  CHECK(info.nodes.front().node == y);
  CHECK(info.nodes.back().predecessors == std::vector<Node>{x});
  CHECK(g.instantiate({HazardPolicy::reject, false}).info().stats.execution_edges == 3);
  auto late = g.add(Command::marker("new"), {z});
  Context context;
  auto run = executable.launch(context.stream());
  CHECK(run.wait().ok());
  CHECK(run.ticket(y).id() < run.ticket(x).id());
  CHECK(run.ticket(z).id() == run.completion().id());
  THROWS(Code::invalid_handle, run.ticket(other));
  THROWS(Code::invalid_handle, run.ticket(late));
  THROWS(Code::invalid_handle, executable.update(1, {{late, Command::marker()}}));
  auto moved = std::move(g);
  CHECK(moved.size() == 4);
  THROWS(Code::invalid_handle, g.size());
  auto old = std::move(run);
  CHECK(old.generation() == 1);
  THROWS(Code::invalid_handle, run.wait());
}

static void memory_aliases() {
  Context context;
  Context separate;
  auto stream = context.stream();
  auto x = context.allocate(20);
  auto y = context.allocate(20);
  Graph g;
  auto a = g.add(Command::fill(x.slice(0, 10), 1));
  auto b = g.add(Command::fill(x.slice(5, 10), 2));
  auto c = g.add(Command::fill(x.slice(10, 10), 3));
  auto d = g.add(Command::copy(y, x));
  auto marker = g.add(Command::marker("quote \" slash \\ newline\n"));
  THROWS(Code::invalid_argument, g.instantiate());
  auto exec = g.instantiate({HazardPolicy::infer, true});
  auto info = exec.info();
  CHECK(info.stats.nodes == 5 && info.stats.queue_slots == 6);
  CHECK(info.stats.declared_edges == 0 && info.stats.execution_edges == 3);
  CHECK(info.stats.inferred_edges == 3);
  CHECK(info.stats.max_level_width == 2 && info.stats.levels == 4);
  CHECK(info.stats.distinct_allocations == 2 && info.stats.distinct_bytes == 40);
  CHECK(info.stats.read_bytes == 20 && info.stats.written_bytes == 50);
  CHECK(info.stats.max_staging_bytes == 40);
  CHECK(info.nodes[1].predecessors == std::vector<Node>{a});
  CHECK(info.nodes[2].inferred == std::vector<Node>{b});
  CHECK(info.nodes[3].inferred == std::vector<Node>{c});
  CHECK(info.nodes[0].critical && !info.nodes[4].critical);
  CHECK(info.sinks == std::vector<Node>({d, marker}));
  const auto dot = exec.dot();
  CHECK(dot.find("style=dashed") != std::string::npos);
  CHECK(dot.find("quote \\\"") != std::string::npos);
  CHECK(dot.find("newline\\\\x0a") != std::string::npos);
  auto run = exec.launch(stream);
  CHECK(run.wait().ok());
  CHECK(run.completion().profile().dependency_count == 2);
  auto bytes = stream.download(y).get();
  for (std::size_t i = 0; i < bytes.size(); ++i) {
    CHECK(bytes[i] == (i < 5 ? 1 : i < 10 ? 2 : 3));
  }
  THROWS(Code::invalid_argument, exec.update(1, {{b, Command::fill(context.allocate(10), 4)}}));
  THROWS(Code::wrong_context, exec.update(1, {{b, Command::fill(separate.allocate(10), 4)}}));
  THROWS(Code::wrong_context, exec.launch(separate.stream()));
  auto foreign = separate.allocate(20);
  g.add(Command::fill(foreign, 0));
  THROWS(Code::wrong_context, g.instantiate({HazardPolicy::infer, true}));
  CHECK(exec.generation() == 1 && exec.launch(stream).wait().ok());
}

static Command writer(Buffer output, std::uint8_t value, checks::Gate* gate = nullptr) {
  return Command::host("produce", {{output, Mode::write}}, [=](Arguments& args) {
    if (gate) {
      gate->hold();
    }
    std::memset(args.write(0), value, args.size(0));
  });
}

static void update_while_running() {
  Context context;
  auto stream = context.stream();
  auto x = context.allocate(6);
  auto y = context.allocate(6);
  auto z = context.allocate(6);
  checks::Gate gate;
  Graph graph;
  auto produce = graph.add(writer(x, 22, &gate));
  auto copy = graph.add(Command::copy(y, x), {produce});
  auto exec = graph.instantiate();
  auto shared = exec;
  auto forked = exec.fork();
  auto old = exec.launch(stream);
  gate.wait();
  THROWS(Code::invalid_argument, exec.update(1, {}));
  THROWS(Code::invalid_argument, exec.update(1, {{copy, Command::marker()}}));
  THROWS(Code::invalid_argument, exec.update(1, {{produce, writer(x.slice(1, 3), 1)}}));
  THROWS(Code::invalid_argument, exec.update(1, {{produce, writer(x, 1)}, {produce, writer(y, 2)}}));
  THROWS(Code::invalid_argument, exec.update(1, {{produce, Command::host("bad", {}, [](Arguments&) {})}}));
  THROWS(Code::invalid_argument, exec.update(1, {
    {produce, Command::host("read", {{x, Mode::read}}, [](Arguments&) {})}
  }));
  CHECK(exec.update(1, {{produce, writer(x, 33)}, {copy, Command::copy(z, x)}}) == 2);
  THROWS(Code::busy, exec.update(1, {{produce, writer(x, 44)}}));
  CHECK(shared.generation() == 2);
  CHECK(forked.generation() == 1);
  auto updated = shared.launch(stream);
  CHECK(old.generation() == 1 && updated.generation() == 2);
  CHECK(updated.completion().query().status == Code::pending);
  gate.open();
  CHECK(old.wait().ok() && updated.wait().ok());
  CHECK(stream.download(y).get() == std::vector<std::uint8_t>(6, 22));
  CHECK(stream.download(z).get() == std::vector<std::uint8_t>(6, 33));
  CHECK(old.ticket(copy).profile().finish_ns <= updated.ticket(produce).profile().start_ns);
  CHECK(forked.launch(stream).wait().ok());
  CHECK(stream.download(x).get() == std::vector<std::uint8_t>(6, 22));
  CHECK(stream.retire(x).wait().ok());
  THROWS(Code::retired, exec.launch(stream));
  THROWS(Code::retired, graph.instantiate());
  auto replacement = context.allocate(6);
  CHECK(exec.update(2, {{produce, writer(replacement, 55)}, {copy, Command::copy(y, replacement)}}) == 3);
  CHECK(exec.launch(stream).wait().ok());
  CHECK(stream.download(y).get() == std::vector<std::uint8_t>(6, 55));
}

static void concurrent_updates() {
  Context context;
  auto output = context.allocate(9);
  Graph g;
  auto fill = g.add(Command::fill(output, 0));
  auto exec = g.instantiate();
  std::array<std::thread, 8> updates;
  std::atomic<int> accepted{0};
  std::atomic<int> rejected{0};
  std::atomic<int> winner{0};
  for (unsigned i = 0; i < updates.size(); ++i) {
    updates[i] = std::thread([&, i] {
      try {
        CHECK(exec.update(1, {{fill, Command::fill(output, i + 1)}}) == 2);
        ++accepted;
        winner = i + 1;
      } catch (const Error& error) {
        CHECK(error.code() == Code::busy);
        ++rejected;
      }
    });
  }
  for (auto& update : updates) {
    update.join();
  }
  CHECK(accepted == 1 && rejected == 7);
  auto stream = context.stream();
  CHECK(exec.launch(stream).wait().ok());
  CHECK(stream.download(output).get() == std::vector<std::uint8_t>(9, winner.load()));
}

static void admission_and_cancel() {
  Options options;
  options.queue_capacity = 4;
  Context context(options);
  auto stream = context.stream();
  auto x = context.allocate(8);
  auto y = context.allocate(8);
  Graph graph;
  auto a = graph.add(Command::fill(x, 9));
  auto b = graph.add(Command::fill(y, 1));
  auto exec = graph.instantiate();
  checks::Gate first;
  auto blocker = stream.submit(Command::host("hold", {}, [&](Arguments&) { first.hold(); }));
  first.wait();
  auto cancelled = exec.launch(stream);
  THROWS(Code::queue_full, exec.launch(stream));
  CHECK(cancelled.cancel_pending() == 2);
  CHECK(cancelled.cancel_pending() == 0);
  CHECK(context.queue_stats().submitted == 4);
  first.open();
  CHECK(blocker.wait().ok());
  CHECK(cancelled.wait().status == Code::dependency_failed);
  CHECK(cancelled.ticket(a).wait().status == Code::cancelled);
  CHECK(cancelled.ticket(b).wait().status == Code::cancelled);
  stream.reset();
  CHECK(stream.download(x).get() == std::vector<std::uint8_t>(8));
  CHECK(stream.retire(y).wait().ok());
  auto submitted = context.queue_stats().submitted;
  THROWS(Code::retired, exec.launch(stream));
  CHECK(context.queue_stats().submitted == submitted);
  CHECK(stream.download(x).get() == std::vector<std::uint8_t>(8));
}

static void reduced_budget() {
  Options options;
  options.dependency_budget = 128;
  Context context(options);
  Graph graph;
  auto output = context.allocate(8);
  auto first = graph.add(Command::fill(output, 0));
  auto last = first;
  for (unsigned i = 1; i <= 128; ++i) {
    last = graph.add(Command::fill(output, i));
  }
  auto executable = graph.instantiate({HazardPolicy::infer});
  CHECK(executable.info().stats.inferred_edges == options.dependency_budget);
  auto stream = context.stream();
  auto run = executable.launch(stream);
  CHECK(run.wait().ok());
  CHECK(run.ticket(last).profile().hazards == 0);
  CHECK(run.ticket(last).profile().dependency_count == 1);
  CHECK(context.queue_stats().peak_dependencies == options.dependency_budget);
  CHECK(stream.download(output).get() == std::vector<std::uint8_t>(8, 128));
  // The stream tail adds one external dependency to the first step.
  THROWS(Code::queue_full, executable.launch(stream));
  stream.reset();
  CHECK(executable.launch(stream).wait().ok());
}

static void branching_and_failures() {
  Context context;
  auto x = context.allocate(7);
  auto y = context.allocate(7);
  auto stream = context.stream();
  checks::Gate gate;
  Graph g;
  auto root = g.add(Command::marker());
  auto a = g.add(writer(x, 8, &gate), {root});
  auto b = g.add(writer(y, 9, &gate), {root});
  auto failure = g.add(Command::host("reject", {}, [](Arguments&) {
    throw Error(Code::malformed_data, "rejected");
  }), {a});
  auto skipped = g.add(writer(x, 33), {failure});
  auto end = g.add(Command::marker("finish"), {skipped, b});
  auto exec = g.instantiate();
  auto run = exec.launch(stream);
  gate.wait(2);
  CHECK(run.ticket(a).query().status == Code::pending);
  CHECK(run.ticket(b).query().status == Code::pending);
  gate.open();
  CHECK(run.wait().origin == run.ticket(failure).id());
  CHECK(run.ticket(end).wait().cause == Code::malformed_data);
  CHECK(run.ticket(skipped).wait().status == Code::dependency_failed);
  auto healthy = context.stream();
  CHECK(healthy.download(x).get().at(0) == 8);
  CHECK(healthy.download(y).get().at(0) == 9);
  auto inherited = exec.launch(healthy, {run.completion()});
  CHECK(inherited.wait().origin == run.ticket(failure).id());
  CHECK(inherited.ticket(root).profile().start_ns == 0);
}

static void capture() {
  Context context;
  Context other;
  auto main = context.stream();
  auto branch = context.stream();
  auto peer = context.stream();
  auto x = context.allocate(16);
  auto y = context.allocate(16);
  Capture recorder(main);
  CHECK(recorder.active());
  THROWS(Code::invalid_argument, recorder.finish());
  THROWS(Code::wrong_context, recorder.record(other.stream()));
  THROWS(Code::wrong_context, recorder.submit(main, Command::fill(other.allocate(4), 0)));
  THROWS(Code::invalid_argument, recorder.barrier({main, main}));
  THROWS(Code::invalid_argument, recorder.barrier({main}));
  THROWS(Code::invalid_handle, recorder.wait(branch, Graph().add(Command::marker())));
  std::thread bad([&] {
    THROWS(Code::busy, recorder.record(main));
    THROWS(Code::busy, recorder.abort());
  });
  bad.join();
  recorder.submit(main, Command::fill(x, 1));
  auto event = recorder.record(main);
  recorder.wait(branch, event);
  recorder.submit(branch, Command::fill(x.slice(4, 5), 2));
  THROWS(Code::invalid_argument, recorder.finish());
  auto fork = recorder.barrier({main, branch, peer});
  auto fork2 = recorder.wait(peer, fork);
  auto copy = recorder.submit(peer, Command::copy(y, x));
  auto join = recorder.wait(main, copy);
  auto g = recorder.finish();
  CHECK(g.predecessors(fork2) == std::vector<Node>{fork});
  CHECK(!recorder.active());
  THROWS(Code::invalid_handle, recorder.record(main));
  CHECK(context.queue_stats().submitted == 0);
  auto exec = g.instantiate();
  CHECK(exec.info().sinks == std::vector<Node>{join});
  auto run = exec.launch(main);
  CHECK(run.wait().ok());
  auto result = main.download(y).get();
  for (std::size_t i = 0; i < result.size(); ++i) {
    CHECK(result[i] == (i >= 4 && i < 9 ? 2 : 1));
  }
  Capture dropped(main);
  dropped.submit(main, Command::fill(y, 0));
  dropped.abort();
  dropped.abort();
  CHECK(!dropped.active());
  CHECK(main.download(y).get() == result);
}

static void randomized_transitive_reduction() {
  constexpr std::size_t n = 32;
  std::minstd_rand rng(1025);
  for (int iteration = 0; iteration < 64; ++iteration) {
    Graph graph;
    std::array<Node, n> nodes;
    std::array<std::size_t, n> permutation;
    std::iota(permutation.begin(), permutation.end(), 0);
    std::shuffle(permutation.begin(), permutation.end(), rng);
    for (auto& node : nodes) {
      node = graph.add(Command::marker());
    }
    bool before[n][n]{};
    for (std::size_t i = 0; i < n; ++i) {
      for (std::size_t j = i + 1; j < n; ++j) {
        if (rng() % 5 == 0) {
          auto a = permutation[i];
          auto b = permutation[j];
          graph.connect(nodes[a], nodes[b]);
          before[a][b] = true;
        }
      }
    }
    for (std::size_t k = 0; k < n; ++k) {
      for (std::size_t i = 0; i < n; ++i) {
        for (std::size_t j = 0; j < n; ++j) {
          before[i][j] |= before[i][k] && before[k][j];
        }
      }
    }
    auto info = graph.instantiate().info();
    for (const auto& node : info.nodes) {
      auto j = node.node.index();
      for (std::size_t i = 0; i < n; ++i) {
        bool redundant = false;
        for (std::size_t k = 0; k < n; ++k) {
          redundant |= before[i][k] && before[k][j];
        }
        auto it = std::find(node.predecessors.begin(), node.predecessors.end(), nodes[i]);
        CHECK((it != node.predecessors.end()) == (before[i][j] && !redundant));
      }
    }
  }
}

int main() {
  structural_errors();
  memory_aliases();
  update_while_running();
  concurrent_updates();
  admission_and_cancel();
  reduced_budget();
  branching_and_failures();
  capture();
  randomized_transitive_reduction();
  std::puts("runtime_b2 graphs: PASS");
}

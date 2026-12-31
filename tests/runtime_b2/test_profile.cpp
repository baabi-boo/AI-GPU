// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <aigpu/graph.hpp>

#include <algorithm>
#include <cstring>
#include <numeric>

using namespace aigpu::b2;

namespace {

Profile example(std::uint64_t job, std::uint64_t stream, std::uint32_t worker,
                std::uint64_t queued, std::uint64_t start, std::uint64_t finish) {
  Profile record;
  record.context = 1;
  record.job = job;
  record.stream = stream;
  record.worker = worker;
  record.label = "unit";
  record.kind = Kind::host;
  record.completion = {Code::success, Code::success, 0};
  record.queued_ns = queued;
  record.start_ns = start;
  record.finish_ns = finish;
  return record;
}

void interval_math() {
  auto a = example(1, 1, 1, 10, 15, 25);
  auto b = example(3, 2, 2, 11, 20, 27);
  auto c = example(4, 1, 1, 12, 25, 28);
  auto d = example(8, 1, 1, 15, 31, 31);
  auto e = example(9, 2, 2, 16, 33, 34);
  a.bytes_read = 42;
  b.bytes_written = 16;
  c.label = "other";
  c.dependency_count = 1;
  c.hazards = 2;
  Timeline timeline({d, a, c, e, b});
  const auto& total = timeline.total();
  CHECK(timeline.context() == 1 && timeline.records().size() == 5);
  CHECK(timeline.records().front().job == 1 && timeline.records().back().job == 9);
  CHECK(total.commands == 5 && total.started == 5 && total.succeeded == 5);
  CHECK(total.elapsed_ns == 24 && total.work_ns == 21 && total.occupied_ns == 14);
  CHECK(total.parallel_ns == 7 && total.peak_concurrency == 2);
  CHECK(total.queue_wait.minimum_ns == 5 && total.queue_wait.median_ns == 13);
  CHECK(total.queue_wait.p95_ns == 17 && total.queue_wait.p99_ns == 17);
  CHECK(total.execution.minimum_ns == 0 && total.execution.maximum_ns == 10);
  CHECK(total.execution.median_ns == 3 && total.response.median_ns == 16);
  CHECK(total.declared_read_bytes == 42 && total.declared_write_bytes == 16);
  CHECK(total.dependencies == 1 && total.hazards == 2);
  CHECK(timeline.by_label().at("unit").commands == 4);
  CHECK(timeline.by_label().at("other").execution.median_ns == 3);
  CHECK(timeline.by_kind().at(Kind::host).occupied_ns == total.occupied_ns);
  CHECK(timeline.by_worker().at(1).parallel_ns == 0);
  CHECK(timeline.by_stream().at(1).work_ns == 13);
  CHECK(timeline.by_stream().at(2).work_ns == 8);
  std::vector<Profile> ordered;
  for (unsigned i = 1; i <= 101; ++i) {
    auto t = i * 1000;
    ordered.push_back(example(i, 1, 1, t, t, t + i));
  }
  Timeline table(ordered);
  CHECK(table.total().execution.p95_ns == 96);
  CHECK(table.total().execution.p99_ns == 100);
  CHECK(table.total().execution.median_ns == 51);
}

void malformed() {
  auto a = example(1, 1, 1, 10, 15, 20);
  auto b = example(2, 1, 2, 11, 16, 30);
  auto bad = b;
  THROWS(Code::invalid_argument, Timeline(std::vector<Profile>{}));
  THROWS(Code::malformed_data, Timeline({a, a}));
  bad.context = 9;
  THROWS(Code::wrong_context, Timeline({a, bad}));
  bad = b;
  bad.worker = 1;
  THROWS(Code::malformed_data, Timeline({a, bad}));
  bad = b;
  bad.completion = {Code::dependency_failed, Code::invalid_argument, 1};
  bad.start_ns = 0;
  bad.worker = 0;
  bad.dependency_count = 1;
  CHECK(Timeline({bad}).total().skipped == 1);
  THROWS(Code::malformed_data, Timeline({a, bad}));
  bad = b;
  bad.completion = {Code::timeout, Code::timeout, 2};
  THROWS(Code::malformed_data, Timeline({bad}));
  bad = b;
  bad.queued_ns = 5;
  THROWS(Code::malformed_data, Timeline({a, bad}));
  bad = b;
  bad.start_ns = 10;
  THROWS(Code::malformed_data, Timeline({bad}));
  bad = b;
  bad.label = std::string("a\0b", 3);
  THROWS(Code::malformed_data, Timeline({bad}));
  bad = b;
  bad.priority = Priority::high;
  THROWS(Code::malformed_data, Timeline({a, bad}));
  bad.kind = static_cast<Kind>(99);
  THROWS(Code::malformed_data, Timeline({bad}));
  bad = b;
  bad.completion = {};
  THROWS(Code::busy, Timeline({bad}));
  auto huge = example(1, 1, 1, 1, 1, UINT64_MAX);
  THROWS(Code::out_of_range, Timeline({huge, b}));
}

std::string live() {
  Options options;
  options.trace_capacity = 64;
  Context context(options);
  Context separate;
  auto primary = context.stream(Priority::high);
  auto peer = context.stream(Priority::low);
  auto data = context.allocate(32);
  checks::Gate gate;
  Graph graph;
  auto join = graph.add(Command::marker("join"));
  auto start = graph.add(Command::fill(data, 4));
  auto branch = [&](Buffer buffer) {
    return graph.add(Command::host("branch", {{buffer, Mode::read_write}}, [&](Arguments& args) {
      gate.hold();
      auto* values = args.write(0);
      for (std::size_t i = 0; i < args.size(0); ++i) {
        ++values[i];
      }
    }), {start});
  };
  auto left = branch(data.slice(0, 16));
  auto right = branch(data.slice(16, 16));
  graph.connect(left, join);
  graph.connect(right, join);
  auto executable = graph.instantiate();
  auto run = executable.launch(primary);
  gate.wait(2);
  THROWS(Code::busy, run.profile());
  THROWS(Code::busy, Timeline({run.ticket(left).profile()}));
  auto independent = peer.marker("quote\" slash\\ newline\n byte\xff");
  CHECK(independent.cancel());
  gate.open();
  CHECK(run.wait().ok() && independent.wait().status == Code::cancelled);
  auto report = run.profile();
  CHECK(report.nodes.size() == 4 && report.generation == 1);
  CHECK(report.nodes.front().node == start && report.nodes.back().node == join);
  CHECK(report.total.started == 4 && report.total.peak_concurrency == 2);
  CHECK(report.total.parallel_ns > 0);
  CHECK(report.total.work_ns == report.total.occupied_ns + report.total.parallel_ns);
  CHECK(report.total.elapsed_ns >= report.critical_work_ns);
  auto l = report.nodes[1].duration_ns;
  auto r = report.nodes[2].duration_ns;
  auto lead = std::max(l, r);
  CHECK(report.critical_work_ns == report.nodes[0].duration_ns + lead + report.nodes[3].duration_ns);
  CHECK(report.nodes[1].slack_ns == lead - l && report.nodes[2].slack_ns == lead - r);
  CHECK(report.nodes.front().slack_ns == 0 && report.nodes.back().slack_ns == 0);
  CHECK(report.critical_path.front() == start);
  for (const auto& node : report.nodes) {
    auto duration = node.profile.finish_ns - node.profile.queued_ns;
    CHECK(duration == node.duration_ns + node.predecessor_wait_ns + node.other_wait_ns);
    CHECK(node.profile.context == context.id() && node.profile.worker > 0);
  }
  CHECK(primary.download(data).get() == std::vector<std::uint8_t>(32, 5));
  peer.reset();
  auto failed = peer.submit(Command::host("reject", {}, [](Arguments&) {
    throw Error(Code::backend_error, "failed");
  }));
  auto skipped = executable.launch(peer);
  CHECK(skipped.wait().origin == failed.id());
  auto suppressed = skipped.profile();
  CHECK(suppressed.critical_path.empty() && suppressed.critical_work_ns == 0);
  CHECK(suppressed.total.started == 0 && suppressed.total.skipped == 4);
  auto cleanup = peer.retire(data);
  CHECK(cleanup.wait().status == Code::dependency_failed);
  CHECK(cleanup.profile().worker > 0);
  auto foreign = separate.stream().marker();
  CHECK(foreign.wait().ok());
  THROWS(Code::wrong_context, Timeline({failed.profile(), foreign.profile()}));
  Timeline trace(context.take_traces());
  CHECK(trace.context() == context.id());
  CHECK(trace.total().cancelled == 1 && trace.total().failed == 1);
  CHECK(trace.total().skipped == 5 && trace.total().succeeded == 5);
  CHECK(trace.total().commands == 12 && trace.total().started == 7);
  CHECK(trace.by_stream().at(primary.id()).commands == 5);
  CHECK(trace.by_stream().at(peer.id()).commands == 7);
  CHECK(trace.by_worker().size() == 2);
  CHECK(trace.by_label().at("branch").started == 2);
  CHECK(trace.by_kind().at(Kind::marker).cancelled == 1);
  CHECK(trace.by_kind().at(Kind::retire).started == 1);
  return trace.json();
}

void partial_trace() {
  Options options;
  options.trace_capacity = 1;
  Context context(options);
  auto stream = context.stream();
  Graph graph;
  graph.add(Command::marker("first"));
  graph.add(Command::marker("second"));
  auto run = graph.instantiate().launch(stream);
  CHECK(run.wait().ok());
  CHECK(run.profile().total.commands == 3 && run.profile().nodes.size() == 2);
  Timeline only_tail(context.take_traces());
  CHECK(only_tail.records().size() == 1 && only_tail.records()[0].job == run.completion().id());
  CHECK(context.queue_stats().dropped_traces == 2);
}

} // namespace

int main(int argc, char** argv) {
  if (argc == 2 && std::strcmp(argv[1], "--json") == 0) {
    auto result = live();
    CHECK(std::fwrite(result.data(), 1, result.size(), stdout) == result.size());
    return 0;
  }
  CHECK(argc == 1);
  interval_math();
  malformed();
  live();
  partial_trace();
  std::puts("runtime_b2 profiles: PASS");
}

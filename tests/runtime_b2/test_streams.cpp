// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <atomic>
#include <cstring>
#include <algorithm>
#include <thread>

using namespace std::chrono_literals;
using namespace aigpu::b2;

static void handles_and_options() {
  Ticket empty;
  CHECK(!empty.valid());
  CHECK(empty.id() == 0);
  THROWS(Code::invalid_handle, empty.query());
  THROWS(Code::invalid_handle, empty.wait());
  THROWS(Code::invalid_handle, empty.profile());
  THROWS(Code::invalid_handle, empty.message());
  THROWS(Code::invalid_handle, empty.cancel());
  CHECK(Stream().id() == 0);
  THROWS(Code::invalid_handle, Stream().query());
  THROWS(Code::invalid_handle, Stream().marker());
  THROWS(Code::invalid_handle, Stream().reset());
  THROWS(Code::invalid_handle, Stream().priority());
  THROWS(Code::invalid_handle, Event().snapshot());

  Options options;
  options.workers = 0;
  THROWS(Code::invalid_argument, Context(options));
  options.workers = 65;
  THROWS(Code::invalid_argument, Context(options));
  options.workers = 1;
  options.queue_capacity = 0;
  THROWS(Code::invalid_argument, Context(options));
  options.queue_capacity = 65537;
  THROWS(Code::invalid_argument, Context(options));
  options.queue_capacity = 8;
  options.dependency_budget = 0;
  THROWS(Code::invalid_argument, Context(options));
  options.dependency_budget = 64;
  options.staging_limit = 0;
  THROWS(Code::invalid_argument, Context(options));
  options.staging_limit = 2;
  options.trace_capacity = 1048577;
  THROWS(Code::invalid_argument, Context(options));
  options.trace_capacity = 4;
  Context context(options);
  THROWS(Code::invalid_argument, context.stream(static_cast<Priority>(77)));
  THROWS(Code::invalid_argument, context.synchronize_for(-1ns));
  auto stream = context.stream();
  THROWS(Code::invalid_argument, stream.synchronize_for(-1ns));
  CHECK(stream.query().ok() && stream.synchronize().ok());
  CHECK(stream.priority() == Priority::normal);
  THROWS(Code::invalid_argument, stream.marker(""));
  THROWS(Code::invalid_argument, stream.marker(std::string(257, 'a')));
  THROWS(Code::invalid_argument, stream.marker(std::string("a\0b", 3)));
  THROWS(Code::invalid_argument, Command::host("bad", {}, {}));
  auto command = Command::marker();
  auto moved = std::move(command);
  THROWS(Code::invalid_handle, command.kind());
  auto ticket = stream.submit(moved);
  CHECK(ticket.wait().ok());
  THROWS(Code::invalid_argument, ticket.wait_for(-2ns));
  CHECK(!ticket.cancel() && ticket.message().empty());
  THROWS(Code::invalid_handle, stream.wait({}));
  THROWS(Code::out_of_range, stream.submit(moved, std::vector<Ticket>(9, ticket)));
  THROWS(Code::out_of_memory, stream.fill(context.allocate(3), 0));
  Context other;
  auto other_stream = other.stream();
  auto other_ticket = other_stream.marker();
  THROWS(Code::wrong_context, stream.wait(other_ticket));
  Event event;
  event.record(stream);
  THROWS(Code::wrong_context, event.record(other_stream));
  CHECK(event.snapshot().generation == 1);
  CHECK(context.owns(stream));
  CHECK(!context.owns(Stream()));
  CHECK(!other.owns(stream));
  CHECK(std::strcmp(name(Code::wrong_context), "wrong_context") == 0);
  CHECK(std::strcmp(name(Kind::marker), "marker") == 0);
  CHECK(std::strcmp(name(static_cast<Kind>(255)), "unknown") == 0);
}

static void snapshot_and_hazards() {
  Options options;
  options.workers = 3;
  options.trace_capacity = 32;
  Context context(options);
  auto a = context.stream(Priority::low);
  auto b = context.stream(Priority::high);
  auto c = context.stream();
  auto memory = context.allocate(32);
  auto x = memory.slice(0, 16);
  auto y = memory.slice(16, 16);
  checks::Gate gate;
  auto blocker = a.submit(Command::host("first", {{x, Mode::write}}, [&](Arguments& args) {
    std::memset(args.write(0), 3, args.size(0));
    gate.hold();
  }));
  gate.wait();
  CHECK(!blocker.cancel());
  CHECK(blocker.query().status == Code::pending);
  CHECK(blocker.wait_for(1ms).status == Code::timeout);
  CHECK(context.synchronize_for(1ms).status == Code::timeout);
  THROWS(Code::busy, a.reset());
  CHECK(a.query().status == Code::pending);
  CHECK(a.synchronize_for(1ms).status == Code::timeout);
  auto overlapping = b.download(memory.slice(8, 12));
  CHECK(overlapping.ticket().profile().hazards == 1);
  CHECK(overlapping.ticket().wait_for(1ms).status == Code::timeout);
  auto disjoint = c.fill(y.slice(4, 12), 9);
  CHECK(disjoint.wait_for(2s).ok());
  CHECK(disjoint.profile().hazards == 0);
  Event event;
  auto first = event.record(a);
  auto wait_first = event.wait(b);
  auto second = event.record(c);
  CHECK(event.snapshot().ticket.id() == second.ticket.id());
  CHECK(first.generation == 1 && second.generation == 2);
  CHECK(second.ticket.wait_for(2s).ok());
  CHECK(wait_first.query().status == Code::pending);
  gate.open();
  CHECK(wait_first.wait_for(2s).ok());
  CHECK(first.ticket.wait().ok());
  auto bytes = overlapping.get();
  CHECK(bytes.size() == 12);
  for (unsigned i = 0; i < 12; ++i) {
    CHECK(bytes[i] == (i < 8 ? 3 : 0));
  }
  CHECK(blocker.profile().finish_ns <= overlapping.ticket().profile().start_ns);
  CHECK(first.ticket.profile().finish_ns <= wait_first.profile().start_ns);
  CHECK(context.synchronize().ok());
  const auto stats = context.queue_stats();
  CHECK(stats.submitted == 6 && stats.succeeded == 6);
  CHECK(stats.running == 0 && stats.outstanding == 0);
  for (const auto& trace : context.take_traces()) {
    CHECK(trace.queued_ns && trace.queued_ns <= trace.start_ns && trace.start_ns <= trace.finish_ns);
    CHECK(trace.completion.ok());
  }
  CHECK(context.take_traces().empty());
}

static void failure_and_reset() {
  Context context;
  auto a = context.stream();
  auto b = context.stream();
  auto c = context.stream();
  auto x = context.allocate(8);
  auto y = context.allocate(8);
  CHECK(a.fill(x, 7).wait().ok());
  checks::Gate gate;
  auto bad = a.submit(Command::host("rollback", {{x, Mode::read_write}, {y, Mode::write}},
                                    [&](Arguments& args) {
    CHECK(args.read(0)[1] == 7);
    args.write(0)[1] = 1;
    args.write(1)[0] = 2;
    gate.hold();
    throw Error(Code::backend_error, "backend rejected");
  }));
  gate.wait();
  auto check_x = b.download(x);
  auto check_y = b.download(y);
  auto poisoned = a.download(x);
  auto explicit_wait = c.wait(bad);
  auto last = c.submit(Command::host("never", {}, [](Arguments&) { CHECK(false); }));
  gate.open();
  CHECK(bad.wait().status == Code::backend_error);
  CHECK(bad.message() == "backend rejected");
  CHECK(check_x.get() == std::vector<std::uint8_t>(8, 7));
  CHECK(check_y.get() == std::vector<std::uint8_t>(8, 0));
  THROWS(Code::dependency_failed, poisoned.get());
  CHECK(explicit_wait.wait().origin == bad.id());
  CHECK(last.wait().cause == Code::backend_error);
  CHECK(last.profile().start_ns == 0);
  CHECK(c.synchronize().status == Code::dependency_failed);
  CHECK(a.marker().wait().origin == bad.id());
  a.reset();
  c.reset();
  CHECK(a.query().ok() && c.marker().wait().ok());
  auto callback = a.submit(Command::host("throw", {}, [](Arguments&) {
    throw std::logic_error("invalid user operation");
  }));
  CHECK(callback.wait().status == Code::callback_failed);
  CHECK(callback.message() == "invalid user operation");
  a.reset();
  CHECK(a.submit(Command::host("throw", {}, [](Arguments&) {
    throw std::bad_alloc();
  })).wait().status == Code::out_of_memory);
  a.reset();
  CHECK(a.submit(Command::host("throw", {}, [](Arguments&) {
    throw Error(Code::success, "spurious status");
  })).wait().status == Code::callback_failed);
  a.reset();
  CHECK(a.submit(Command::host("throw", {}, [](Arguments&) { throw 7; })).wait().status
        == Code::callback_failed);
  auto stats = context.queue_stats();
  CHECK(stats.failed == 5);
  CHECK(stats.skipped == 4);
  CHECK(stats.submitted == stats.succeeded + stats.failed + stats.skipped);
}

static void capacity_and_priority() {
  Options options;
  options.workers = 1;
  options.queue_capacity = 5;
  options.trace_capacity = 2;
  Context context(options);
  auto normal = context.stream();
  auto high = context.stream(Priority::high);
  auto low = context.stream(Priority::low);
  checks::Gate gate;
  auto blocker = normal.submit(Command::host("hold", {}, [&](Arguments&) { gate.hold(); }));
  gate.wait();
  auto value = context.allocate(8);
  auto cancelled = normal.fill(value, 44);
  auto slow = low.marker("low");
  auto fast = high.marker("high");
  auto skipped = normal.marker("cascade");
  THROWS(Code::queue_full, high.marker());
  THROWS(Code::queue_full, high.retire(value));
  CHECK(value.active());
  CHECK(cancelled.cancel());
  CHECK(!cancelled.cancel());
  CHECK(cancelled.query().status == Code::pending);
  CHECK(context.queue_stats().outstanding == 5);
  gate.open();
  CHECK(blocker.wait().ok());
  CHECK(slow.wait().ok());
  CHECK(fast.profile().finish_ns <= slow.profile().start_ns);
  CHECK(cancelled.wait().status == Code::cancelled);
  CHECK(skipped.wait().cause == Code::cancelled);
  CHECK(skipped.wait().origin == cancelled.id());
  CHECK(cancelled.profile().start_ns == 0);
  const auto traces = context.take_traces();
  CHECK(traces.size() == 2);
  CHECK(traces[0].job == skipped.id() && traces[1].job == slow.id());
  auto stats = context.queue_stats();
  CHECK(stats.succeeded == 3 && stats.cancelled == 1 && stats.skipped == 1);
  CHECK(stats.dropped_traces == 3);
  CHECK(stats.peak_outstanding == 5);
  CHECK(low.download(value).get() == std::vector<std::uint8_t>(8));
}

static void dependency_budget() {
  Options options;
  options.dependency_budget = 1;
  Context context(options);
  auto writer = context.stream();
  auto reader = context.stream();
  auto third = context.stream();
  auto value = context.allocate(9);
  checks::Gate gate;
  auto held = writer.submit(Command::host("hold", {{value, Mode::write}},
                                          [&](Arguments&) { gate.hold(); }));
  gate.wait();
  auto first = reader.download(value);
  auto stats = context.queue_stats();
  CHECK(stats.dependencies == 1 && stats.peak_dependencies == 1);
  THROWS(Code::queue_full, third.download(value));
  THROWS(Code::queue_full, third.wait(held));
  THROWS(Code::queue_full, writer.retire(value));
  CHECK(value.active());
  CHECK(context.queue_stats().submitted == 2);
  gate.open();
  CHECK(first.ticket().wait().ok());
  CHECK(context.queue_stats().dependencies == 0);
  CHECK(writer.retire(value).wait().ok());
  CHECK(!value.active());
}

static void aging() {
  Options options;
  options.workers = 1;
  options.trace_capacity = 256;
  Context context(options);
  auto low = context.stream(Priority::low);
  auto high = context.stream(Priority::high);
  checks::Gate gate;
  auto blocker = high.submit(Command::host("hold", {}, [&](Arguments&) { gate.hold(); }));
  gate.wait();
  auto item = low.marker();
  for (unsigned i = 0; i < 128; ++i) {
    high.marker();
  }
  gate.open();
  CHECK(high.synchronize().ok());
  CHECK(item.wait().ok() && blocker.wait().ok());
  const auto traces = context.take_traces();
  CHECK(traces.size() == 130);
  CHECK(traces[65].job == item.id());
}

static void callback_boundaries() {
  Context context;
  auto stream = context.stream();
  checks::Gate gate;
  auto first = stream.submit(Command::host("nested", {}, [&](Arguments&) {
    gate.hold();
    auto queued = stream.marker();
    CHECK(queued.wait().status == Code::would_deadlock);
    CHECK(context.synchronize().status == Code::would_deadlock);
    CHECK(stream.synchronize().status == Code::would_deadlock);
    THROWS(Code::would_deadlock, context.close());
  }));
  gate.wait();
  gate.open();
  CHECK(first.wait_for(5s).ok());
  CHECK(stream.synchronize().ok());
  auto owner = std::make_shared<Context>();
  std::weak_ptr<Context> observer = owner;
  auto last = owner->stream();
  checks::Gate teardown;
  auto release = last.submit(Command::host("drop last", {}, [owner, &teardown](Arguments&) {
    teardown.hold();
  }));
  teardown.wait();
  owner.reset();
  teardown.open();
  CHECK(release.wait_for(5s).ok());
  CHECK(observer.expired());
  THROWS(Code::closed, last.marker());
}

static void escaped_worker_error() {
  Context context;
  auto stream = context.stream();
  auto peer = context.stream();
  checks::Gate blocked;
  checks::Gate closing;
  auto error = stream.submit(Command::host("uncaught close", {}, [&](Arguments&) {
    closing.hold();
    context.close();
  }));
  closing.wait();
  auto held = peer.submit(Command::host("independent", {}, [&](Arguments&) { blocked.hold(); }));
  blocked.wait();
  closing.open();
  CHECK(context.synchronize_for(5ms).status == Code::timeout);
  CHECK(error.wait().status == Code::callback_failed);
  CHECK(error.wait().origin == error.id());
  CHECK(error.message().find("worker cannot join") != std::string::npos);
  CHECK(held.query().status == Code::pending);
  blocked.open();
  CHECK(held.wait().ok());
  for (auto sentinel : {Code::pending, Code::timeout, Code::would_deadlock, Code::cancelled,
                        Code::dependency_failed, static_cast<Code>(UINT32_MAX)}) {
    stream.reset();
    auto trial = stream.submit(Command::host("reserved result", {}, [sentinel](Arguments&) {
      throw Error(sentinel, "sentinel");
    }));
    CHECK(trial.wait().status == Code::callback_failed);
  }
}

static void concurrent_submission() {
  Options options;
  options.workers = 4;
  options.trace_capacity = 1024;
  Context context(options);
  auto shared = context.stream();
  auto value = context.allocate(4);
  auto increment = Command::host("increment", {{value, Mode::read_write}}, [](Arguments& args) {
    std::uint32_t current;
    std::memcpy(&current, args.read(0), sizeof(current));
    ++current;
    std::memcpy(args.write(0), &current, sizeof(current));
  });
  std::vector<std::thread> callers;
  for (unsigned i = 0; i < 4; ++i) {
    callers.emplace_back([&, i] {
      auto stream = i < 2 ? shared : context.stream();
      for (unsigned j = 0; j < 128; ++j) {
        stream.submit(increment);
      }
    });
  }
  for (auto& thread : callers) {
    thread.join();
  }
  auto bytes = shared.download(value).get();
  std::uint32_t actual;
  std::memcpy(&actual, bytes.data(), sizeof(actual));
  CHECK(actual == 512);
  auto traces = context.take_traces();
  CHECK(traces.size() == 513);
  for (std::size_t i = 0; i < traces.size(); ++i) {
    CHECK(traces[i].job == i + 1);
  }
  std::thread a([&] { context.close(); });
  std::thread b([&] { context.close(); });
  a.join();
  b.join();
  CHECK(shared.synchronize().ok());
  THROWS(Code::closed, shared.submit(increment));
  THROWS(Code::closed, context.allocate(1));
  THROWS(Code::closed, context.stream());
  THROWS(Code::closed, shared.reset());
}

int main() {
  handles_and_options();
  snapshot_and_hazards();
  failure_and_reset();
  capacity_and_priority();
  dependency_budget();
  aging();
  callback_boundaries();
  escaped_worker_error();
  concurrent_submission();
  std::puts("runtime_b2 streams: PASS");
}

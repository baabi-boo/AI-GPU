// SPDX-License-Identifier: Apache-2.0
#include "workload.hpp"
#include <aigpu/graph.hpp>
#include <aigpu/ccl/channel.hpp>
#include <thread>

#include <algorithm>

namespace workload {
namespace {

constexpr transport::Call call{1984, 120s};

Bytes inputs(const TensorPlan& plan, Rank rank) {
  const auto& request = plan.request();
  const auto size = plan.input(rank).bytes();
  if (!reduces(request.operation)) {
    Bytes bytes(size);
    for (std::size_t i = 0; i < bytes.size(); ++i) {
      bytes[i] = static_cast<std::uint8_t>(rank * 117 + i * 39 + 255);
    }
    return bytes;
  }
  std::vector<float> values(size / element_bytes(request.type));
  for (std::size_t i = 0; i < values.size(); ++i) {
    const auto offset = static_cast<int>((i + rank) % 7) - 3;
    values[i] = request.type == Type::i8 ? (i % 2 ? -85.f : 80.f) : offset * .75f;
    if (i == 3 && request.type != Type::i8) {
      values[i] = rank ? 0.0f : -0.0f;
    }
  }
  if (values.size() > 4 && request.type == Type::f32) {
    values[4] = rank ? 0x1p-149f : -0x1p-149f;
  }
  return encode(request.type, values);
}

void check(const resident::Work& planned, const resident::Counters& actual) {
  const auto& observed = actual.work;
  CHECK(planned.pack_elements == observed.pack_elements);
  CHECK(planned.accept_elements == observed.accept_elements);
  CHECK(planned.combine_elements == observed.combine_elements);
  CHECK(planned.publish_elements == observed.publish_elements);
  CHECK(planned.launches == observed.launches);
  CHECK(planned.send_packets == observed.send_packets);
  CHECK(planned.receive_packets == observed.receive_packets);
  CHECK(planned.upload_bytes == observed.upload_bytes);
  CHECK(planned.download_bytes == observed.download_bytes);
  CHECK((actual.profiled && planned.launches) || actual.launch_ns == 0);
}

void verify(Session& session, const TensorRequest& request, Options options,
            bool mixed = false, bool profile = true) {
  const auto rank = session.comm.rank();
  const auto ranks = session.comm.size();
  auto tensor = TensorPlan::compile(suite::network(ranks), request, options);
  auto program = Program::prepare(tensor);
  std::vector<Bytes> data;
  for (Rank i = 0; i < ranks; ++i) {
    data.push_back(inputs(tensor, i));
  }
  const auto reference = execute(tensor, data);
  const auto& expected = reference[rank];
  ++session.exchanges;
  if (mixed && rank == 0) {
    const auto result = session.comm.execute(program, {data[0].data(), data[0].size()}, call);
    CHECK(result.local.bytes == expected.bytes && result.local.saturated == expected.saturated);
    return;
  }
  const auto plan = RankPlan::compile(program, rank, {11});
  const auto& local = tensor.plan().local(rank);
  auto queue = profile ? session.queue
                       : session.device.queue({b2::Priority::normal, false, 1, 128});
  vx::Buffer input;
  vx::WaitList dependencies;
  if (!data[rank].empty()) {
    // A non-aligned view tests slice offsets in both DMA and kernel arguments.
    input = session.device.allocate(data[rank].size() + 5).slice(3, data[rank].size());
    dependencies.push_back(session.queue.write(input, data[rank].data(), input.size()));
  }
  const auto before = queue.stats();
  const auto result = session.engine.run(queue, session.comm, plan, input, call, dependencies);
  const auto after = queue.stats();
  check(plan.work(), result.counters);
  session.launches += result.counters.work.launches;
  CHECK(result.counters.profiled == profile);
  CHECK(result.receipt.report.traffic.sent_payload == local.stats.sent_bytes);
  CHECK(result.receipt.report.traffic.received_payload == local.stats.received_bytes);
  CHECK(result.receipt.global.transfers == tensor.plan().transfers().size());
  CHECK(result.receipt.global.payload_bytes == tensor.plan().estimate().payload_bytes);
  CHECK(result.receipt.saturated == expected.saturated);
  CHECK(after.launches - before.launches == plan.work().launches);
  CHECK(after.host_to_device - before.host_to_device == plan.work().upload_bytes);
  CHECK(after.device_to_host - before.device_to_host == plan.work().download_bytes);
  CHECK(!after.in_flight && !after.failed);
  CHECK(result.output.size() == expected.bytes.size());
  if (result.output.size()) {
    CHECK(session.pool.owns(result.output));
    CHECK(!result.output.overlaps(input));
    const auto bytes = session.queue.read(result.output).get();
    if (bytes != expected.bytes) {
      auto mismatch = std::mismatch(bytes.begin(), bytes.end(), expected.bytes.begin());
      std::fprintf(stderr, "rank=%u %s %s %s offset=%zu actual=%u expected=%u\n", rank,
                   name(request.operation), name(request.type), name(request.reduction),
                   std::size_t(mismatch.first - bytes.begin()), *mismatch.first, *mismatch.second);
    }
    CHECK(bytes == expected.bytes);
  }
  if (input.size()) {
    CHECK(session.queue.read(input).get() == data[rank]);
  }
}

void graph(Session& session) {
  const auto rank = session.comm.rank();
  const auto ranks = session.comm.size();
  auto tensor = TensorPlan::compile(suite::network(ranks), TensorRequest::all_reduce(Type::f32, {7}));
  auto plan = RankPlan::compile(Program::prepare(tensor), rank, {5});
  auto buffer = session.pool.allocate(28);
  b2::Context context;
  auto stream = context.stream();
  vx::Bridge bridge(stream, session.queue);
  auto source = context.allocate(buffer.size());
  auto target = context.allocate(buffer.size());
  auto stats = context.allocate(resident::Counters::bytes);
  FAILS(Code::invalid_shape, session.engine.command(bridge, session.comm, plan, buffer, {}, call));
  FAILS(Code::invalid_shape, session.engine.command(bridge, session.comm, plan, buffer, buffer,
                                                     call, stats.slice(0, 7)));
  b2::Graph graph;
  graph.add(bridge.upload(buffer, source));
  auto node = graph.add(session.engine.command(bridge, session.comm, plan, buffer, buffer, call, stats));
  graph.add(bridge.download(target, buffer));
  auto compiled = graph.instantiate({b2::HazardPolicy::infer});
  CHECK(compiled.info().stats.levels == 3);
  for (int iteration : {1, 3}) {
    const auto value = static_cast<float>(iteration * (rank + 1));
    auto bytes = encode(Type::f32, std::vector<float>(7, value));
    CHECK(stream.upload(source, bytes.data(), bytes.size()).wait().ok());
    auto execution = compiled.launch(stream);
    CHECK(execution.wait().ok());
    const auto profile = execution.ticket(node).profile();
    CHECK(profile.kind == b2::Kind::native_client);
    CHECK(profile.bytes_read == buffer.size());
    CHECK(profile.bytes_written == buffer.size() + stats.size());
    auto output = stream.download(target).get();
    const auto sum = float(iteration * ranks * (ranks + 1) / 2);
    CHECK(decode(Type::f32, output) == std::vector<float>(7, sum));
    const auto counters = resident::Counters::read(stream.download(stats).get());
    check(plan.work(), counters);
    session.launches += counters.work.launches;
    ++session.exchanges;
  }

  // A callback failure drains earlier queue work and preserves its own
  // status. Device writes are separate from host buffer transactions.
  CHECK(stream.fill(target, 7).wait().ok());
  auto command = bridge.sequence("sequence abort", {{target, b2::Mode::write}},
                                 {{buffer, b2::Mode::write}},
                                 [buffer](const vx::Queue& queue, b2::Arguments& args) {
    queue.fill(buffer, 17);
    std::memset(args.write(0), 1, args.size(0));
    throw b2::Error(b2::Code::malformed_data, "sequence error");
  });
  CHECK(stream.submit(command).wait().status == b2::Code::malformed_data);
  CHECK(session.queue.stats().in_flight == 0);
  CHECK(session.queue.read(buffer).get() == Bytes(buffer.size(), 17));
  stream.reset();
  CHECK(stream.download(target).get() == Bytes(buffer.size(), 7));
}

void wait_active(const Communicator& comm) {
  auto deadline = std::chrono::steady_clock::now() + 30s;
  while (!comm.progress().active && std::chrono::steady_clock::now() < deadline) {
    std::this_thread::yield();
  }
  CHECK(comm.progress().active);
}

void overlap(Session& session) {
  // A private one-rank operation submits actual RV64 work to another
  // queue while the first channel waits for its missing peer.
  auto local = Communicator::local(1, 3921);
  auto tensor = TensorPlan::compile(suite::network(1), TensorRequest::all_reduce(Type::i8, {17}));
  auto plan = RankPlan::compile(Program::prepare(tensor), 0);
  auto input = session.pool.allocate(17);
  auto queue = session.device.queue();
  auto ready = queue.fill(input, 7);
  auto result = session.engine.run(queue, local[0], plan, input, call, {ready});
  CHECK(queue.read(result.output).get() == Bytes(17, 7));
  CHECK(result.counters.work.launches == 2);
  session.launches += result.counters.work.launches;
  ++session.exchanges;
}

void progress(Session& session) {
  const auto rank = session.comm.rank();
  auto comm = *session.comm.split(5021, 0, rank, call).child;
  const auto tensor = TensorPlan::compile(suite::network(2), TensorRequest::all_reduce(Type::f32, {7}));
  const auto plan = RankPlan::compile(Program::prepare(tensor), rank, {5});
  const auto before = session.queue.stats().host_to_device;
  auto binding = session.engine.prepare(session.queue, plan);
  CHECK(binding.queue().handle() == session.queue.handle());
  CHECK(binding.plan().rank() == rank);
  CHECK(session.queue.stats().host_to_device - before == plan.workspace().mappings);
  CHECK(binding.work().upload_bytes + plan.workspace().mappings == plan.work().upload_bytes);
  auto x = session.pool.allocate(28);
  auto y = session.pool.allocate(28);
  const auto a = encode(Type::f32, std::vector<float>(7, float(rank + 1)));
  const auto b = encode(Type::f32, std::vector<float>(7, float(rank + 2)));
  auto first_ready = session.queue.write(x, a.data(), a.size());
  auto second_ready = session.queue.write(y, b.data(), b.size());

  FAILS(Code::invalid_argument, resident::Channel(comm, {0}));
  {
    resident::Channel limited(comm, {2, 27, 1});
    FAILS(Code::resource_limit, limited.submit(binding, x, call));
    FAILS(Code::invalid_shape, limited.submit(binding, {}, call));
    FAILS(Code::invalid_argument, limited.submit(binding, x, {1, 0ms}));
    CHECK(!limited.stats().accepted);
  }
  CHECK(!comm.progress().aborted);
  resident::Channel channel(comm, {2, 56, 2});
  FAILS(Code::resource_limit, channel.submit(binding, x, call, {first_ready, second_ready, first_ready}));
  if (rank) {
    session.comm.barrier(call);
  }
  auto first = channel.submit(binding, x, call, {first_ready});
  auto second = channel.submit(binding, y, {1985, 120s}, {second_ready});
  CHECK(first.id() == 1 && second.id() == 2);
  FAILS(Code::invalid_argument, first.wait_for(-1ms));
  if (!rank) {
    wait_active(comm);
    FAILS(Code::invalid_order, binding.run(comm, x, call));
    FAILS(Code::resource_limit, channel.submit(binding, x, call));
    CHECK(!first.wait_for(1ms) && !second.ready());
    auto pending = channel.stats();
    CHECK(pending.active && pending.pending == 2 && pending.input_bytes == 56);
    CHECK(pending.dependencies == 2 && pending.peak_pending == 2);
    overlap(session);
    CHECK(comm.progress().active && !first.ready());
    session.comm.barrier(call);
  }
  auto waiter = std::async(std::launch::async, [&] { channel.close(); });
  channel.close();
  waiter.get();
  auto stats = channel.stats();
  CHECK(stats.accepted == 2 && stats.completed == 2 && !stats.pending && !stats.dependencies);
  CHECK(!stats.aborted && !stats.active && !stats.accepting && !stats.failed && !stats.skipped);
  CHECK(!stats.input_bytes && stats.peak_input_bytes <= 56 && stats.peak_dependencies <= 2);
  CHECK(first.ready() && second.ready());
  FAILS(Code::invalid_order, channel.submit(binding, x, call));
  auto one = first.get();
  auto two = second.get();
  check(binding.work(), one.counters);
  check(binding.work(), two.counters);
  CHECK(one.receipt.report.sequence == 1 && two.receipt.report.sequence == 2);
  CHECK(!one.output.overlaps(two.output));
  CHECK(decode(Type::f32, session.queue.read(first.get().output).get()) == std::vector<float>(7, 3));
  CHECK(decode(Type::f32, session.queue.read(two.output).get()) == std::vector<float>(7, 5));
  session.launches += one.counters.work.launches + two.counters.work.launches;
  session.exchanges += 2;

  auto stopped = *session.comm.split(5022, 0, rank, call).child;
  if (!rank) {
    resident::Channel cancellable(stopped);
    auto active = cancellable.submit(binding, x, call);
    auto queued = cancellable.submit(binding, y, call);
    wait_active(stopped);
    cancellable.abort();
    cancellable.close();
    FAILS(Code::aborted, active.get());
    FAILS(Code::aborted, queued.get());
    CHECK(cancellable.stats().failed == 1 && cancellable.stats().skipped == 1);
    CHECK(cancellable.stats().aborted);
    FAILS(Code::aborted, cancellable.submit(binding, x, call));
    session.comm.barrier(call);
  } else {
    session.comm.barrier(call);
    FAILS(Code::transport_error, binding.run(stopped, x, call));
  }
  // Reuse mappings after an aborted transaction on independent streams.
  auto recovered = binding.run(comm, x, call);
  CHECK(recovered.receipt.report.sequence == 3);
  CHECK(session.queue.read(recovered.output).get() == session.queue.read(one.output).get());
  session.launches += recovered.counters.work.launches;
  ++session.exchanges;
}

void rejection(Session& session) {
  const auto rank = session.comm.rank();
  const auto ranks = session.comm.size();
  auto split = session.comm.split(9012, 0, rank, call);
  auto comm = *split.child;
  const auto request = TensorRequest::all_reduce(Type::i8, {9}, Reduction::sum, Overflow::reject);
  auto tensor = TensorPlan::compile(suite::network(ranks), request);
  auto plan = RankPlan::compile(Program::prepare(tensor), rank);
  auto input = session.pool.allocate(9);
  auto output = session.pool.allocate(9);
  session.queue.fill(input, 98).wait();
  session.queue.fill(output, 0x45).wait();
  b2::Context context;
  auto stream = context.stream();
  vx::Bridge bridge(stream, session.queue);
  auto result = stream.submit(session.engine.command(bridge, comm, plan, input, output, call)).wait();
  CHECK(result.status == b2::Code::out_of_range || result.status == b2::Code::backend_error);
  CHECK(comm.progress().aborted);
  CHECK(session.queue.read(output).get() == Bytes(9, 0x45));
  CHECK(!session.comm.progress().aborted);
  // Only the malformed source should identify a nonfinite input. Its
  // peers see the disconnected private streams.
  auto second = session.comm.split(9013, 0, rank, call);
  auto fp = TensorPlan::compile(suite::network(ranks), TensorRequest::all_reduce(Type::f32, {2}));
  auto test = RankPlan::compile(Program::prepare(fp), rank);
  input = session.pool.allocate(8);
  session.queue.fill(input, rank == 0 ? 255 : 0).wait();
  FAILS(rank == 0 ? Code::non_finite : Code::transport_error,
        session.engine.run(session.queue, *second.child, test, input, call));
  CHECK(second.child->progress().aborted);
  session.comm.barrier(call);
}

} // namespace

void smoke(Session& session) {
  CHECK(session.comm.size() == 2);
  verify(session, TensorRequest::all_reduce(Type::f32, {5}), {Algorithm::ring, 128});
}

void pair(Session& session) {
  smoke(session);
  verify(session, TensorRequest::all_reduce(Type::f16, {2, 7}, Reduction::product),
         {Algorithm::double_tree, 256}, false, false);
  verify(session, TensorRequest::all_reduce(Type::bf16, {3, 5}, Reduction::mean),
         {Algorithm::hierarchical, 128});
  verify(session, TensorRequest::all_reduce(Type::e4m3fn, {9}, Reduction::maximum),
         {Algorithm::pairwise, 256});
  verify(session, TensorRequest::all_reduce(Type::e5m2, {8}, Reduction::minimum),
         {Algorithm::ring, 64});
  verify(session, TensorRequest::all_reduce(Type::i8, {2, 7}), {Algorithm::double_tree, 96});
  verify(session, TensorRequest::all_to_all_v(Type::i8, {3, 0, 2}, 1, {2, 3, 4, 1}),
         {Algorithm::pairwise, 7});
  rejection(session);
  graph(session);
  progress(session);
}

void triple(Session& session) {
  CHECK(session.comm.size() == 3);
  verify(session, TensorRequest::all_gather(Type::f32, {3, 7}, 1, {1, 4, 2}),
         {Algorithm::ring, 21});
  verify(session, TensorRequest::reduce_scatter(Type::bf16, {2, 5, 2}, 1, {3, 0, 2}),
         {Algorithm::hierarchical, 192});
  verify(session, TensorRequest::all_reduce(Type::bf16, {15}, Reduction::mean),
         {Algorithm::double_tree, 128}, true);
  auto whole = TensorRequest{Operation::broadcast, Type::e5m2, {4, 9}};
  whole.root = 2;
  verify(session, whole, {Algorithm::double_tree, 32});
  whole.operation = Operation::reduce;
  verify(session, whole, {Algorithm::pairwise, 1024});
  whole.operation = Operation::send_receive;
  whole.destination = 0;
  verify(session, whole, {Algorithm::ring, 13});
  auto split = TensorRequest::all_gather(Type::f16, {2, 9}, 1, {4, 2, 3});
  split.operation = Operation::gather;
  split.root = 1;
  verify(session, split, {Algorithm::hierarchical, 9});
  split.operation = Operation::scatter;
  verify(session, split, {Algorithm::ring, 11});
  verify(session, TensorRequest::all_reduce(Type::f32, {0, 4}), {Algorithm::automatic});
  graph(session);
}

} // namespace workload

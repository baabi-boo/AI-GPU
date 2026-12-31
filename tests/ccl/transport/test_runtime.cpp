// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/distributed.hpp>
#include <aigpu/graph.hpp>

#include <future>

namespace {

using namespace suite;
using namespace aigpu::ccl::transport;
using namespace std::chrono_literals;
namespace rt = aigpu::b2;

template <typename Function>
void rejected(rt::Code code, Function attempt) {
  try {
    attempt();
  } catch (const rt::Error& error) {
    CHECK(error.code() == code);
    return;
  }
  CHECK(false);
}

void stream(const Communicator& rank, const Program& program) {
  rt::Context context;
  auto compute = context.stream();
  auto comm = context.stream();
  auto data = context.allocate(6);
  auto record = context.allocate(rt::DistributedStats::bytes);
  auto other = context.allocate(10);
  std::promise<void> release;
  auto latch = release.get_future().share();
  std::promise<void> entered;
  auto work = compute.submit(rt::Command::host("compute", {{other, rt::Mode::write}},
                                              [&](rt::Arguments& arguments) {
    entered.set_value();
    CHECK(latch.wait_for(45s) == std::future_status::ready);
    std::memset(arguments.write(0), 67, arguments.size(0));
  }));
  CHECK(entered.get_future().wait_for(10s) == std::future_status::ready);
  const auto v = static_cast<std::uint8_t>(rank.rank() + 1);
  const Bytes source{1, 2, 3, 4, v, 100};
  auto command = rt::distributed(rank, program, {data, data}, {913, 10s}, record);
  CHECK(command.uses().size() == 3);
  rt::Graph graph;
  auto send = graph.add(rt::Command::upload(data, source.data(), source.size()));
  auto sync = graph.add(rt::distributed_barrier(rank, {914, 10s}), {send});
  auto reduce = graph.add(command, {sync});
  auto executable = graph.instantiate();
  for (std::uint64_t iteration = 1; iteration <= 4; ++iteration) {
    auto run = executable.launch(comm);
    CHECK(run.wait().ok());
    CHECK(run.ticket(reduce).profile().bytes_read == 6);
    CHECK(comm.download(data).get() == Bytes{3, 6, 9, 12, 6, 127});
    auto result = rt::DistributedStats::read(comm.download(record).get());
    auto expected = program.tensor().plan().local(rank.rank()).stats;
    CHECK(result.local.epoch == rank.epoch() && result.local.tag == 913);
    CHECK(result.local.sequence == iteration * 2 && result.local.elapsed_ns > 0);
    CHECK(result.local.traffic.sent_payload == expected.sent_bytes);
    CHECK(result.local.traffic.received_payload == expected.received_bytes);
    CHECK(result.global.transfers == program.tensor().plan().estimate().transfers);
    CHECK(result.global.combined_elements == 12 && result.global.saturated_elements == 3);
    CHECK(result.saturated_elements == 1);
  }
  auto final = comm.submit(rt::distributed_barrier(rank, {915, 10s}, record));
  CHECK(final.wait().ok());
  release.set_value();
  CHECK(work.wait().ok());
  CHECK(work.profile().start_ns <= final.profile().start_ns);
  CHECK(work.profile().finish_ns >= final.profile().finish_ns);
  auto result = rt::DistributedStats::read(comm.download(record).get());
  CHECK(result.global.payload_bytes == 0 && !result.saturated_elements);
  CHECK(result.local.sequence == 9 && result.local.tag == 915);
  CHECK(result.local.traffic.sent_bytes > 0 && !result.local.traffic.sent_payload);
  CHECK(compute.download(other).get() == Bytes(10, 67));
}

void views(const Communicator& rank, const Program& program) {
  rt::Context context;
  auto comm = context.stream();
  auto source = context.allocate(4);
  auto target = context.allocate(11);
  auto table = context.allocate(rt::DistributedStats::bytes);
  const auto id = rank.rank();
  const Bytes values = id == 0 ? Bytes{2, 1, 5, 4} : Bytes{3, 6, 0, 0};
  comm.upload(source, values.data(), values.size());
  comm.fill(target, 255);
  rt::RankTensors operands;
  if (id == 0) {
    operands.input = rt::TensorView::contiguous(source, 1, {2, 2}).reverse(1);
  } else if (id == 2) {
    operands.input = rt::TensorView::contiguous(source.slice(0, 2), 1, {2, 1});
  }
  operands.output = rt::TensorView::strided(target, 1, {2, 3}, {6, 2}, 0);
  auto command = rt::distributed_views(rank, program, operands, {77, 10s}, table);
  CHECK(comm.submit(command).wait().ok());
  CHECK(comm.download(target).get() == Bytes{1, 255, 2, 255, 3, 255, 4, 255, 5, 255, 6});
  auto stats = rt::DistributedStats::read(comm.download(table).get());
  CHECK(stats.local.sequence == 10 && !stats.global.combined_elements);
  CHECK(stats.local.traffic.received_bytes >= stats.local.traffic.received_payload);
}

void failure(const Communicator& rank, const Program& strict) {
  rt::Context context;
  auto stream = context.stream();
  auto data = context.allocate(6);
  auto record = context.allocate(rt::DistributedStats::bytes);
  stream.fill(data, 122);
  stream.fill(record, 183);
  auto command = rt::distributed(rank, strict, {data, data}, {77, 10s}, record);
  auto ticket = stream.submit(command);
  auto result = ticket.wait();
  CHECK(result.status == rt::Code::out_of_range || result.status == rt::Code::backend_error);
  CHECK(rank.progress().aborted && rank.progress().completed == 10);
  stream.reset();
  CHECK(stream.download(data).get() == Bytes(6, 122));
  CHECK(stream.download(record).get() == Bytes(rt::DistributedStats::bytes, 183));
}

void lifecycle() {
  auto group = Communicator::local(3, 177, {}, 1024);
  auto topology = network(3);
  auto request = TensorRequest::all_reduce(Type::i8, {2, 3});
  auto normal = Program::prepare(TensorPlan::compile(topology, request));
  request.overflow = Overflow::reject;
  auto strict = Program::prepare(TensorPlan::compile(topology, request));
  auto gather = Program::prepare(TensorPlan::compile(topology,
      TensorRequest::all_gather(Type::i8, {2, 3}, 1, {2, 0, 1})));
  std::vector<std::future<void>> workers;
  for (auto rank : group) {
    workers.push_back(std::async(std::launch::async, [&, rank] {
      stream(rank, normal);
      views(rank, gather);
      failure(rank, strict);
    }));
  }
  for (auto& worker : workers) {
    worker.get();
  }
}

void invalid() {
  auto single = Communicator::local(1, 43).front();
  auto pair = Communicator::local(2, 44);
  auto request = TensorRequest::all_reduce(Type::i8, {3, 3});
  auto one = Program::prepare(TensorPlan::compile(network(1), request));
  auto two = Program::prepare(TensorPlan::compile(network(2), request));
  rt::Context context;
  auto data = context.allocate(9);
  auto table = context.allocate(rt::DistributedStats::bytes);
  auto wrong = rt::Code::invalid_argument;
  rejected(wrong, [&] { rt::distributed(single, two, {data, data}); });
  rejected(wrong, [&] { rt::distributed(single, one, {{}, data}); });
  rejected(wrong, [&] { rt::distributed_barrier(single, {4, 0ms}); });
  rejected(wrong, [&] { rt::distributed_barrier(single, {}, data); });
  rejected(wrong, [&] { rt::distributed(single, one, {data, table.slice(1, 9)}, {}, table); });
  rejected(wrong, [] { rt::DistributedStats::read({}); });
  auto stream = context.stream();
  auto missing = rt::distributed(pair[0], two, {data, data}, {8, 15ms});
  CHECK(stream.submit(missing).wait().status == rt::Code::backend_error);
  CHECK(pair[0].progress().aborted);
}

} // namespace

int main() {
  lifecycle();
  invalid();
  return suite::done("distributed B2 graph");
}

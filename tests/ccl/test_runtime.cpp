// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"
#include <aigpu/collective.hpp>
#include <aigpu/graph.hpp>

#include <future>

namespace {

using namespace suite;
namespace rt = aigpu::b2;
using namespace std::chrono_literals;

template <typename Function>
void refused(rt::Code expected, Function call) {
  try {
    call();
  } catch (const rt::Error& error) {
    CHECK(error.code() == expected);
    return;
  }
  CHECK(false);
}

void overlap() {
  auto plan = Plan::compile(network(3), Request::all_reduce(Type::i8, 3));
  rt::Context context;
  auto compute = context.stream();
  auto transfer = context.stream();
  auto record = context.allocate(rt::CollectiveStats::bytes);
  auto operands = context.allocate(9);
  auto other = context.allocate(8);
  std::vector<rt::RankBuffers> ranks;
  for (std::size_t i = 0; i < 3; ++i) {
    auto slice = operands.slice(i * 3, 3);
    ranks.push_back({slice, slice});
  }
  auto command = rt::collective(plan, ranks, record);
  CHECK(command.uses().size() == 7);
  CHECK(command.label() == "aigpuCCL host all_reduce");
  std::promise<void> started;
  std::promise<void> release;
  auto hold = release.get_future().share();
  auto gate = compute.submit(rt::Command::host("independent", {{other, rt::Mode::write}},
                                               [&](rt::Arguments& args) {
    started.set_value();
    CHECK(hold.wait_for(30s) == std::future_status::ready);
    std::memset(args.write(0), 7, args.size(0));
  }));
  CHECK(started.get_future().wait_for(15s) == std::future_status::ready);
  const Bytes seed{100, 2, 3, 4, 5, 6, 50, 8, 9};
  transfer.upload(operands, seed.data(), seed.size());
  auto ticket = transfer.submit(command);
  auto completion = ticket.wait_for(15s);
  release.set_value();
  CHECK(gate.wait().ok());
  CHECK(completion.ok());
  auto profile = ticket.profile();
  CHECK(gate.profile().start_ns <= profile.start_ns);
  CHECK(gate.profile().finish_ns >= profile.finish_ns);
  CHECK(profile.bytes_read == 9 && profile.bytes_written == 41);
  CHECK(transfer.download(other).get() == Bytes(8, 7));
  CHECK(transfer.download(operands).get() == Bytes{127, 15, 18, 127, 15, 18, 127, 15, 18});
  auto measured = rt::CollectiveStats::read(transfer.download(record).get());
  CHECK(measured.transfers == plan.estimate().transfers);
  CHECK(measured.payload_bytes == plan.estimate().payload_bytes);
  CHECK(measured.combined_elements == 6 && measured.saturated_elements == 3);

  auto wrong = ranks;
  wrong.pop_back();
  refused(rt::Code::invalid_argument, [&] { rt::collective(plan, wrong); });
  wrong = ranks;
  wrong[1].output = operands.slice(2, 3);
  refused(rt::Code::invalid_argument, [&] { rt::collective(plan, wrong); });
  wrong[1].output = {};
  refused(rt::Code::invalid_argument, [&] { rt::collective(plan, wrong); });
  refused(rt::Code::invalid_argument, [&] { rt::collective(plan, ranks, other); });
  refused(rt::Code::invalid_argument, [&] { rt::CollectiveStats::read(seed); });
  rt::Context foreign;
  refused(rt::Code::wrong_context, [&] { foreign.stream().submit(command); });
  CHECK(transfer.retire(operands).wait().ok());
  refused(rt::Code::retired, [&] { transfer.submit(command); });
}

void graph() {
  auto topology = network(2);
  rt::Context context;
  auto stream = context.stream();
  auto lhs = context.allocate(6);
  auto rhs = context.allocate(6);
  auto result = context.allocate(6);
  auto stats = context.allocate(32);
  const Bytes seed{9, 7, 2, 3, 4, 9};
  std::vector<rt::RankBuffers> ranks{{lhs, result}, {rhs, rhs}};
  auto schedule = TensorRequest::all_reduce(Type::i8, {2, 3});
  const auto sum = TensorPlan::compile(topology, schedule);
  auto maximum = schedule;
  maximum.reduction = Reduction::maximum;
  auto max_plan = TensorPlan::compile(topology, maximum);
  rt::Graph graph;
  auto a = graph.add(rt::Command::upload(lhs, seed.data(), seed.size()));
  auto b = graph.add(rt::Command::fill(rhs, 5));
  auto reduce = graph.add(rt::collective(sum, ranks, stats), {a, b});
  auto instance = graph.instantiate();
  CHECK(instance.info().stats.read_bytes == 12);
  auto first = instance.launch(stream);
  CHECK(first.wait().ok());
  CHECK(stream.download(result).get() == Bytes{14, 12, 7, 8, 9, 14});
  CHECK(stream.download(rhs).get() == Bytes{14, 12, 7, 8, 9, 14});
  auto copy = instance.fork();
  auto generation = instance.update(instance.generation(),
                                    {{reduce, rt::collective(max_plan, ranks, stats)}});
  auto second = instance.launch(stream);
  CHECK(second.generation() == generation && second.wait().ok());
  CHECK(stream.download(result).get() == Bytes{9, 7, 5, 5, 5, 9});
  CHECK(copy.launch(stream).wait().ok());
  CHECK(stream.download(result).get() == Bytes{14, 12, 7, 8, 9, 14});

  auto reject = schedule;
  reject.overflow = Overflow::reject;
  auto strict = TensorPlan::compile(topology, reject);
  instance.update(generation, {{b, rt::Command::fill(rhs, 121)},
                                {reduce, rt::collective(strict, ranks, stats)}});
  auto previous = stream.download(stats).get();
  auto failed = instance.launch(stream);
  CHECK(!failed.wait().ok());
  CHECK(failed.ticket(reduce).query().status == rt::Code::out_of_range);
  CHECK(stream.marker().wait().cause == rt::Code::out_of_range);
  auto independent = context.stream();
  CHECK(independent.download(result).get() == Bytes{14, 12, 7, 8, 9, 14});
  CHECK(independent.download(rhs).get() == Bytes(6, 121));
  CHECK(independent.download(stats).get() == previous);
}

void strided() {
  rt::Context context;
  auto stream = context.stream();
  const auto operation = TensorRequest::all_gather(Type::i8, {2, 3}, 1, {1, 0, 2});
  auto plan = TensorPlan::compile(network(3), operation);
  auto input = context.allocate(4);
  auto broadcast = context.allocate(1);
  auto first = context.allocate(13);
  auto second = context.allocate(6);
  auto third = context.allocate(6);
  auto a = rt::TensorView::contiguous(broadcast, 1, {1}).broadcast({2, 1});
  auto b = rt::TensorView::contiguous(input, 1, {2, 2}).reverse(1);
  auto x = rt::TensorView::strided(first, 1, {2, 3}, {7, -2}, 5);
  auto y = rt::TensorView::contiguous(second, 1, {3, 2}).transpose(0, 1);
  auto z = rt::TensorView::contiguous(third, 1, {2, 3});
  std::vector<rt::RankTensors> views{{a, x}, {std::nullopt, y}, {b, z}};
  auto command = rt::collective_views(plan, views);
  const Bytes data{1, 2, 3, 4};
  stream.upload(input, data.data(), data.size());
  stream.fill(first, 40);
  stream.fill(broadcast, 8);
  CHECK(stream.submit(command).wait().ok());
  CHECK(stream.download(first).get() == Bytes{40, 1, 40, 2, 40, 8, 40, 40, 3, 40, 4, 40, 8});
  CHECK(stream.download(second).get() == Bytes{8, 8, 2, 4, 1, 3});
  CHECK(stream.download(third).get() == Bytes{8, 2, 1, 8, 4, 3});
  views[0].output = a.broadcast({2, 3});
  refused(rt::Code::access_denied, [&] { rt::collective_views(plan, views); });
  views[0].output = x;
  views[1].input = a;
  refused(rt::Code::invalid_argument, [&] { rt::collective_views(plan, views); });
  views[1].input.reset();
  views[2].input = a;
  refused(rt::Code::invalid_argument, [&] { rt::collective_views(plan, views); });
}

void fault() {
  rt::Context context;
  auto stream = context.stream();
  auto buffer = context.allocate(5);
  auto record = context.allocate(32);
  auto plan = Plan::compile(network(2), Request::send_receive(Type::i8, 4, 0, 1));
  auto move = rt::collective(plan, {{buffer.slice(0, 4), {}}, {{}, buffer.slice(1, 4)}});
  const Bytes data{1, 2, 3, 4, 5};
  stream.upload(buffer, data.data(), data.size());
  CHECK(stream.submit(move).wait().ok());
  CHECK(stream.download(buffer).get() == Bytes{1, 1, 2, 3, 4});
  stream.fill(buffer, 255);
  stream.fill(record, 33);
  auto bad = Plan::compile(network(1), Request::all_reduce(Type::f32, 1));
  auto task = rt::collective(bad, {{buffer.slice(0, 4), buffer.slice(1, 4)}}, record);
  CHECK(stream.submit(task).wait().status == rt::Code::malformed_data);
  stream.reset();
  CHECK(stream.download(buffer).get() == Bytes(5, 255));
  CHECK(stream.download(record).get() == Bytes(32, 33));
  auto zero = Plan::compile(network(3), Request::all_to_all(Type::f32, 0));
  CHECK(stream.submit(rt::collective(zero, std::vector<rt::RankBuffers>(3), record)).wait().ok());
  CHECK(stream.download(record).get() == Bytes(32, 0));
}

} // namespace

int main() {
  overlap();
  graph();
  strided();
  fault();
  return suite::done("host streams and graph replay");
}

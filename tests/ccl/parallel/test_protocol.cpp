// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"

namespace parallel {
namespace {

template <typename Action>
void fail_group(const std::vector<Communicator>& group, Code reason, Action run) {
  std::vector<std::future<Code>> jobs;
  for (const auto& comm : group) {
    jobs.push_back(std::async(std::launch::async, [comm, &run] {
      try {
        run(comm);
      } catch (const Error& e) {
        CHECK(comm.progress().aborted);
        FAILS(Code::aborted, comm.barrier());
        return e.code();
      }
      CHECK(false);
      return Code::internal_error;
    }));
  }
  bool observed = false;
  for (auto& job : jobs) {
    auto code = job.get();
    observed |= code == reason;
    if (code != reason && code != Code::transport_error && code != Code::aborted
        && code != Code::disconnected) {
      std::fprintf(stderr, "unexpected code %d for expected %d\n", int(code), int(reason));
    }
    CHECK(code == reason || code == Code::transport_error || code == Code::aborted
          || code == Code::disconnected);
  }
  CHECK(observed);
}

void disagreement() {
  auto shape = training();
  Strategy strategy;
  strategy.widths = {2, 1, 2};
  strategy.owner = 1;
  strategy.comparison_bytes = 5;
  auto topology = network(3);
  auto model = Model::compile(topology, shape, strategy);
  auto full = generate(shape);
  auto shards = model.split(full);
  for (int mode = 0; mode < 10; ++mode) {
    auto inputs = shards;
    auto& input = inputs[2];
    auto other = strategy;
    auto config = shape;
    Code expected = Code::corrupt_message;
    switch (mode) {
    case 0:
      input.enabled.back() ^= 1;
      break;
    case 1:
      input.upstream.back() = std::nextafter(input.upstream.back(), INFINITY);
      break;
    case 2:
      input.operands[AIGPU_FFN_CHANNEL][0] += 1;
      break;
    case 3:
      other.owner = 0;
      break;
    case 4:
      other.widths = {1, 2, 2};
      break;
    case 5:
      ++other.comparison_bytes;
      break;
    case 6:
      config.alpha = -config.alpha;
      break;
    case 7:
      input.operands[AIGPU_FFN_GATE].clear();
      expected = Code::invalid_shape;
      break;
    case 8:
      input.hidden_keep.back() = 2;
      expected = Code::invalid_argument;
      break;
    case 9:
      input.operands[AIGPU_FFN_DOWN][0] = NAN;
      expected = Code::non_finite;
      break;
    }
    auto different = Model::compile(topology, config, other);
    fail_group(Communicator::local(3, 170 + mode), expected, [&](const Communicator& comm) {
      const auto& plan = comm.rank() == 2 ? different : model;
      plan.host(comm, inputs[comm.rank()], {442, 10s});
    });
  }
  fail_group(Communicator::local(3, 202), Code::invalid_order, [&](const Communicator& comm) {
    model.host(comm, shards[comm.rank()], {comm.rank(), 10s});
  });
}

void limits() {
  auto shape = minimal();
  auto model = Model::compile(network(2), shape);
  auto inputs = model.split(generate(shape));
  auto singleton = Communicator::local(1, 610);
  FAILS(Code::invalid_rank, model.host(singleton[0], inputs[0]));
  CHECK(singleton[0].progress().aborted);
  for (int i = 0; i < 4; ++i) {
    transport::Limits limits;
    switch (i) {
    case 0:
      limits.agreement_bytes = model.program().agreement_bytes() - 1;
      break;
    case 1:
      limits.metadata_bytes = 32;
      break;
    case 2:
      limits.gathered_bytes = 200;
      break;
    case 3:
      limits.packet_bytes = model.program().largest_packet() - 1;
      break;
    }
    fail_group(Communicator::local(2, 613 + i, limits), Code::resource_limit,
               [&](const Communicator& comm) {
      model.host(comm, inputs[comm.rank()]);
    });
  }
  auto blocked = Communicator::local(2, 621);
  FAILS(Code::timeout, model.host(blocked[0], inputs[0], {1, 5ms}));
  CHECK(blocked[0].progress().aborted);
  auto invalid = Communicator::local(2, 622);
  FAILS(Code::invalid_argument, model.host(invalid[0], inputs[0], {1, 25h}));
  CHECK(invalid[0].progress().aborted);
  fail_group(Communicator::local(2, 623), Code::invalid_argument, [&](const Communicator& comm) {
    model.host(comm, inputs[comm.rank()], {2, 5s}, comm.rank());
  });
}

void overflow() {
  auto config = minimal();
  config.input = config.rows = config.output = 1;
  config.hidden = 2;
  auto model = Model::compile(network(2), config);
  auto inputs = generate(config);
  inputs.operands[AIGPU_FFN_X] = {1};
  inputs.operands[AIGPU_FFN_GATE] = {1, 1};
  inputs.operands[AIGPU_FFN_DOWN] = {2e38f, 2e38f};
  auto shards = model.split(inputs);
  fail_group(Communicator::local(2, 624), Code::overflow, [&](const Communicator& comm) {
    model.host(comm, shards[comm.rank()]);
  });
  shards[0].operands[AIGPU_FFN_GATE][0] = 2;
  fail_group(Communicator::local(2, 625), Code::overflow, [&](const Communicator& comm) {
    model.host(comm, shards[comm.rank()]);
  });
  inputs.operands[AIGPU_FFN_DOWN][1] = -2e38f;
  CHECK(model.combine(evaluate(model, inputs)).result == Floats{0});
}

void replay() {
  auto shape = training();
  shape.rows = 13;
  shape.input = 12;
  Strategy strategy;
  strategy.comparison_bytes = 211;
  strategy.collective.packet_bytes = 512;
  auto model = Model::compile(network(2), shape, strategy);
  transport::Limits limits;
  limits.metadata_bytes = 211;
  limits.gathered_bytes = 2 * 211 + 12;
  auto run = [&](std::uint64_t epoch) {
    auto group = Communicator::local(2, epoch, limits, 1024);
    for (std::size_t i = 0; i < 8; ++i) {
      auto full = generate(shape, epoch + 7 * i);
      auto shards = model.split(full);
      auto tag = i * 2;
      auto before = group[0].progress().completed;
      auto worker = [&](Rank rank) {
        auto actual = model.host(group[rank], shards[rank], {tag, 10s}, UINT32_MAX);
        report(model, rank, tag, before, actual.report);
        CHECK(actual.report.reduction.epoch == epoch);
        CHECK(group[rank].barrier({tag + 1, 10s}).sequence == actual.report.reduction.sequence + 1);
        return actual.tensors;
      };
      auto first = std::async(std::launch::async, worker, 0);
      auto second = worker(1);
      close(model.combine({first.get(), second}), model.reference(full));
    }
  };
  auto first = std::async(std::launch::async, run, 690);
  run(691);
  first.get();
}

} // namespace
} // namespace parallel

int main() {
  parallel::disagreement();
  parallel::limits();
  parallel::overflow();
  parallel::replay();
  return suite::done("MLP agreement, failure and session reuse");
}

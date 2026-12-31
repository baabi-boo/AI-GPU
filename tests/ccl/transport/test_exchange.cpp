// SPDX-License-Identifier: Apache-2.0
#include "../check.hpp"
#include <aigpu/ccl/transport.hpp>

#include <future>
#include <numeric>

namespace {

using namespace suite;
using namespace aigpu::ccl::transport;
using namespace std::chrono_literals;

Input input(const Bytes& data) {
  return {data.data(), data.size()};
}

template <typename Function>
void parallel(const std::vector<Communicator>& group, Function run) {
  std::vector<std::future<void>> active;
  for (const auto& member : group) {
    active.push_back(std::async(std::launch::async, run, member));
  }
  for (auto& worker : active) {
    worker.get();
  }
}

void control(Rank ranks) {
  auto group = Communicator::local(ranks, 1007 + ranks, {}, 4096);
  std::vector<Bytes> rows;
  Shape columns;
  Shape matrix;
  for (Rank rank = 0; rank < ranks; ++rank) {
    rows.emplace_back(rank * 1701, static_cast<std::uint8_t>(rank));
    columns.push_back(rank + 3);
    for (Rank peer = 0; peer < ranks; ++peer) {
      matrix.push_back(10 * rank + peer);
    }
  }
  parallel(group, [&](const Communicator& comm) {
    const auto rank = comm.rank();
    CHECK(rank < ranks && comm.size() == ranks && comm.epoch() == 1007 + ranks);
    CHECK(!comm.progress().completed && !comm.progress().active && !comm.progress().aborted);
    CHECK(comm.limits().metadata_bytes >= rows[rank].size());
    const auto first = comm.gather(input(rows[rank]), {999});
    CHECK(first.records == rows && first.report.tag == 999 && first.report.sequence == 1);
    const auto second = comm.lengths(columns[rank], {55});
    CHECK(second.lengths == columns && second.report.sequence == 2);
    auto begin = matrix.begin() + rank * ranks;
    auto third = comm.counts({begin, begin + ranks}, {777});
    CHECK(third.lengths == matrix && third.report.epoch == 1007 + ranks);
    const auto fourth = comm.barrier();
    CHECK(fourth.sequence == 4);
    const auto& bytes = fourth.traffic;
    const auto frames = rank ? 1 : ranks - 1;
    CHECK(bytes.sent_frames == frames && bytes.received_frames == frames);
    CHECK(bytes.sent_bytes == frames * 64 && bytes.received_bytes == frames * 64);
    CHECK(!bytes.sent_payload && !bytes.received_payload);
    CHECK(comm.progress().completed == 4 && !comm.progress().active);
  });
}

std::vector<TensorRequest> requests(Type type, Rank ranks) {
  const auto last = ranks - 1;
  Shape lengths(ranks);
  Shape matrix;
  for (Rank rank = 0; rank < ranks; ++rank) {
    lengths[rank] = rank ? rank + 1 : 0;
    for (Rank peer = 0; peer < ranks; ++peer) {
      matrix.push_back((rank + 2 * peer) % 4);
    }
  }
  const Shape dimensions{3, std::accumulate(lengths.begin(), lengths.end(), std::size_t(0)), 2};
  return {
    TensorRequest::all_reduce(type, {4, 7}),
    TensorRequest::all_reduce(type, {7, 1, 3}, Reduction::product),
    TensorRequest::all_reduce(type, {0, 3}, Reduction::mean),
    {Operation::reduce, type, {5, 2}, 0, {}, Reduction::maximum, Overflow::saturate, last},
    {Operation::broadcast, type, {1, 17}, 0, {}, Reduction::sum, Overflow::saturate, last},
    TensorRequest::reduce_scatter(type, dimensions, 1, lengths, Reduction::minimum),
    TensorRequest::all_gather(type, dimensions, 1, lengths),
    TensorRequest::all_to_all_v(type, {2, 0, 3}, 1, matrix),
    {Operation::scatter, type, dimensions, 1, lengths, Reduction::sum, Overflow::saturate, last},
    {Operation::gather, type, dimensions, 1, lengths, Reduction::sum, Overflow::saturate, last},
    {Operation::send_receive, type, {5, 5}, 0, {}, Reduction::sum, Overflow::saturate, last, 0}
  };
}

struct Trial {
  Program program;
  std::vector<Bytes> data;
  std::vector<Result> expected;
};

Trial trial(const Topology& topology, const TensorRequest& request, Algorithm algorithm) {
  auto tensor = TensorPlan::compile(topology, request, {algorithm, 64});
  auto program = Program::prepare(tensor);
  CHECK(program.agreement_bytes() != 0 && program.largest_packet() <= 64);
  std::vector<Bytes> data;
  for (Rank rank = 0; rank < topology.size(); ++rank) {
    auto size = tensor.input(rank).bytes() / element_bytes(request.type);
    std::vector<float> values;
    for (std::size_t i = 0; i < size; ++i) {
      values.push_back(static_cast<int>((rank * 29 + i * 7) % 149) - 65);
    }
    data.push_back(encode(request.type, values));
  }
  auto expected = execute(tensor, data);
  return {std::move(program), std::move(data), std::move(expected)};
}

void collectives(Rank ranks) {
  const auto topology = network(ranks);
  auto group = Communicator::local(ranks, 1, {}, 2048);
  std::vector<Trial> programs;
  for (auto algorithm : algorithms) {
    for (auto type : types) {
      for (const auto& request : requests(type, ranks)) {
        programs.push_back(trial(topology, request, algorithm));
      }
    }
  }
  std::vector<std::uint64_t> sent(ranks);
  std::vector<std::uint64_t> received(ranks);
  parallel(group, [&](const Communicator& comm) {
    const auto rank = comm.rank();
    std::uint64_t sequence = 0;
    for (const auto& setup : programs) {
      const auto& program = setup.program;
      const auto& plan = program.tensor().plan();
      const auto& stats = plan.local(rank).stats;
      const auto outcome = comm.execute(program, input(setup.data[rank]), {sequence % 7, 15s});
      const auto& report = outcome.report;
      CHECK(report.tag == sequence % 7 && report.sequence == sequence + 1);
      CHECK(outcome.local.bytes == setup.expected[rank].bytes);
      CHECK(outcome.local.saturated == setup.expected[rank].saturated);
      CHECK(outcome.global.saturated_elements == std::accumulate(
          setup.expected.begin(), setup.expected.end(), std::size_t(0),
          [](std::size_t value, const auto& result) { return value + result.saturated; }));
      CHECK(outcome.global.transfers == plan.estimate().transfers);
      CHECK(outcome.global.payload_bytes == plan.estimate().payload_bytes);
      CHECK(report.traffic.sent_payload == stats.sent_bytes);
      CHECK(report.traffic.received_payload == stats.received_bytes);
      sent[rank] += report.traffic.sent_bytes;
      received[rank] += report.traffic.received_bytes;
      ++sequence;
    }
    CHECK(comm.progress().completed == programs.size());
  });
  CHECK(std::accumulate(sent.begin(), sent.end(), UINT64_C(0))
        == std::accumulate(received.begin(), received.end(), UINT64_C(0)));
}

void backpressure() {
  constexpr Rank ranks = 4;
  auto mesh = Mesh::create(ranks, 1024);
  std::vector<Communicator> group;
  for (Rank rank = 0; rank < ranks; ++rank) {
    group.push_back(Communicator::attach(rank, mesh.descriptors(rank), 41));
  }
  mesh.close();
  CHECK(!mesh.size());
  const auto gather = TensorRequest::all_gather(Type::i8, {10, 16384 * ranks}, 1);
  const auto plan = TensorPlan::compile(network(ranks), gather, {Algorithm::ring});
  parallel(group, [&](const Communicator& comm) {
    const auto rank = comm.rank();
    const Bytes data(10 * 16384, static_cast<std::uint8_t>(rank + 1));
    const auto actual = comm.execute(plan, input(data), {0xdeadbeef});
    CHECK(actual.global.payload_bytes == data.size() * ranks * (ranks - 1));
    CHECK(actual.local.bytes.size() == data.size() * ranks);
    for (std::size_t offset = 0; offset < actual.local.bytes.size(); ++offset) {
      CHECK(actual.local.bytes[offset] == (offset / 16384) % ranks + 1);
    }
  });
}

void inferred() {
  const auto graph = network(5);
  const auto group = Communicator::local(5, 883);
  parallel(group, [&](const Communicator& comm) {
    const Rank rank = comm.rank();
    const auto lengths = comm.lengths(rank);
    const auto gather = TensorRequest::all_gather(Type::bf16, {3, 10}, 1, lengths.lengths);
    const auto plan = TensorPlan::compile(graph, gather, {Algorithm::hierarchical, 18});
    auto values = encode(Type::bf16, std::vector<float>(rank * 3, rank));
    const auto result = comm.execute(plan, input(values));
    std::vector<float> expected;
    for (int row = 0; row < 3; ++row) {
      for (Rank peer = 0; peer < comm.size(); ++peer) {
        expected.insert(expected.end(), peer, peer);
      }
    }
    CHECK(decode(Type::bf16, result.local.bytes) == expected);
    const auto reduce = TensorRequest::reduce_scatter(Type::bf16, {3, 10}, 1, lengths.lengths,
                                                        Reduction::mean);
    auto recovery = comm.execute(TensorPlan::compile(graph, reduce), input(result.local.bytes));
    CHECK(recovery.local.bytes == values);
  });
}

} // namespace

int main() {
  for (auto ranks : {1u, 2u, 5u}) {
    control(ranks);
    collectives(ranks);
  }
  control(13);
  inferred();
  backpressure();
  return suite::done("local streams");
}

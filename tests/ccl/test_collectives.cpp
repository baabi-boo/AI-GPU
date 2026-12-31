// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"

#include <algorithm>
#include <numeric>
#include <random>

using namespace suite;

namespace {

void append(Bytes& bytes, const Bytes& suffix) {
  bytes.insert(bytes.end(), suffix.begin(), suffix.end());
}

Bytes sequence(Rank sender, Rank target, std::size_t count, Type type) {
  Bytes result(count * element_bytes(type));
  for (std::size_t i = 0; i < result.size(); ++i) {
    result[i] = static_cast<std::uint8_t>(sender * 73 + target * 41 + i * 123);
  }
  if (result.size() >= 4) {
    // Copy-only operations must transport NaNs and arbitrary bit patterns.
    std::fill_n(result.begin(), 4, 255);
  }
  return result;
}

void verify(const Topology& topology, const Request& request, const std::vector<Bytes>& input,
            const std::vector<Bytes>& expected, std::size_t packet) {
  CHECK(std::strcmp(name(request.operation), "unknown"));
  for (const auto algorithm : algorithms) {
    Options options;
    options.algorithm = algorithm;
    options.packet_bytes = packet;
    auto plan = Plan::compile(topology, request, options);
    plan.verify();
    CHECK(std::strcmp(name(plan.algorithm()), "unknown"));
    CHECK(algorithm == Algorithm::automatic || plan.algorithm() == algorithm);
    CHECK(plan.routes().topology().size() == topology.size());
    CHECK(plan.order().size() == topology.size());
    CHECK(plan.options().packet_bytes == packet);
    CHECK(plan.layout().ranks() == topology.size());
    auto got = execute(plan, input);
    CHECK(got.size() == topology.size());
    std::size_t inputs = 0;
    std::size_t outputs = 0;
    std::size_t staging = 0;
    for (Rank rank = 0; rank < topology.size(); ++rank) {
      inputs += input[rank].size();
      outputs += expected[rank].size();
      staging += plan.local(rank).stats.workspace_bytes;
      CHECK(plan.layout().at(rank).input_bytes == input[rank].size());
      CHECK(plan.layout().extents()[rank].output_bytes == expected[rank].size());
      CHECK(got[rank].bytes == expected[rank]);
    }
    CHECK(plan.layout().input_bytes() == inputs);
    CHECK(plan.layout().output_bytes() == outputs);
    CHECK(plan.estimate().workspace_bytes == staging);
    CHECK(plan.estimate().payload_bytes <= plan.estimate().routed_bytes);
    for (const auto& part : plan.segments()) {
      CHECK(part.wire_bytes <= packet && part.wire_bytes);
    }
  }
}

void copies(Rank ranks, Type type) {
  const auto topology = network(ranks);
  const auto root = ranks - 1;
  const auto count = 13;
  std::vector<Bytes> input(ranks);
  std::vector<Bytes> output(ranks);
  input[root] = sequence(root, 0, count, type);
  output[0] = input[root];
  verify(topology, Request::send_receive(type, count, root, 0), input, output, 17);
  std::fill(output.begin(), output.end(), input[root]);
  verify(topology, Request::broadcast(type, count, root), input, output, 17);
  Bytes gathered;
  for (Rank rank = 0; rank < ranks; ++rank) {
    input[rank] = sequence(rank, root, count, type);
    append(gathered, input[rank]);
  }
  output.assign(ranks, {});
  output[root] = gathered;
  verify(topology, Request::gather(type, count, root), input, output, 100);
  verify(topology, Request::scatter(type, count, root), output, input, 100);
  output.assign(ranks, gathered);
  verify(topology, Request::all_gather(type, count), input, output, 100);

  gathered.clear();
  std::vector<std::size_t> counts;
  for (Rank rank = 0; rank < ranks; ++rank) {
    counts.push_back((rank * 31) % 17);
    input[rank] = sequence(rank, 1, counts.back(), type);
    append(gathered, input[rank]);
  }
  output.assign(ranks, gathered);
  verify(topology, Request::all_gather_v(type, counts), input, output, 19);
  output.assign(ranks, {});
  output[root] = gathered;
  auto variable = Request::gather(type, 0, root);
  variable.counts = counts;
  verify(topology, variable, input, output, 51);
  variable.operation = Operation::scatter;
  verify(topology, variable, output, input, 51);

  for (bool varying : {false, true}) {
    input.assign(ranks, {});
    output.assign(ranks, {});
    counts.clear();
    for (Rank source = 0; source < ranks; ++source) {
      for (Rank target = 0; target < ranks; ++target) {
        const auto cells = varying ? (source * 5 + target * 3) % 11 : count;
        counts.push_back(cells);
        auto block = sequence(source, target, cells, type);
        append(input[source], block);
        append(output[target], block);
      }
    }
    auto request = varying ? Request::all_to_all_v(type, counts) : Request::all_to_all(type, count);
    verify(topology, request, input, output, 21);
  }
}

std::vector<float> reference(const std::vector<std::vector<float>>& values, Reduction op) {
  std::vector<float> result;
  for (std::size_t i = 0; i < values[0].size(); ++i) {
    long double sum = values[0][i];
    for (std::size_t rank = 1; rank < values.size(); ++rank) {
      const long double value = values[rank][i];
      switch (op) {
      case Reduction::mean:
      case Reduction::sum:
        sum += value;
        break;
      case Reduction::product:
        sum *= value;
        break;
      case Reduction::maximum:
        sum = std::max(sum, value);
        break;
      case Reduction::minimum:
        sum = std::min(sum, value);
        break;
      }
    }
    if (op == Reduction::mean) {
      sum /= values.size();
    }
    result.push_back(static_cast<float>(sum));
  }
  return result;
}

void arithmetic(Rank ranks, Type type, Reduction op) {
  const auto topology = network(ranks);
  const auto root = ranks / 2;
  std::vector<std::size_t> lengths;
  std::size_t elements = 0;
  for (Rank rank = 0; rank < ranks; ++rank) {
    lengths.push_back((2 * rank + 7) % 10);
    elements += lengths.back();
  }
  std::vector<Bytes> inputs;
  std::vector<std::vector<float>> values;
  for (Rank rank = 0; rank < ranks; ++rank) {
    std::vector<float> data;
    for (std::size_t i = 0; i < elements; ++i) {
      const int bits = int((i * 13 + rank * 7) % 15) - 7;
      const float scale = type == Type::i8 ? 1 : 0.25f;
      data.push_back(scale * bits);
    }
    inputs.push_back(encode(type, data));
    values.push_back(decode(type, inputs.back()));
  }
  auto expected = encode(type, reference(values, op));
  std::vector<Bytes> outputs(ranks, expected);
  verify(topology, Request::all_reduce(type, elements, op), inputs, outputs, 97);
  outputs.assign(ranks, {});
  outputs[root] = expected;
  verify(topology, Request::reduce(type, elements, root, op), inputs, outputs, 81);

  std::size_t cursor = 0;
  for (Rank rank = 0; rank < ranks; ++rank) {
    const auto bytes = lengths[rank] * element_bytes(type);
    outputs[rank].assign(expected.begin() + cursor, expected.begin() + cursor + bytes);
    cursor += bytes;
  }
  verify(topology, Request::reduce_scatter_v(type, lengths, op), inputs, outputs, 71);
  const auto count = elements / ranks;
  const auto bytes = count * element_bytes(type);
  for (Rank rank = 0; rank < ranks; ++rank) {
    inputs[rank].resize(bytes * ranks);
    outputs[rank].assign(expected.begin() + rank * bytes, expected.begin() + (rank + 1) * bytes);
  }
  verify(topology, Request::reduce_scatter(type, count, op), inputs, outputs, 1024);
}

void shape_errors() {
  const auto topology = network(3);
  const auto good = Request::all_reduce(Type::f32, 4);
  auto invalid = good;
  invalid.destination = 2;
  FAILS(Code::invalid_argument, Plan::compile(topology, invalid));
  invalid = good;
  invalid.root = 2;
  FAILS(Code::invalid_argument, Plan::compile(topology, invalid));
  invalid = good;
  invalid.reduction = Reduction(8);
  FAILS(Code::invalid_argument, Plan::compile(topology, invalid));
  invalid = Request::broadcast(Type::i8, 2, 1);
  invalid.reduction = Reduction::mean;
  FAILS(Code::invalid_argument, Plan::compile(topology, invalid));
  FAILS(Code::invalid_argument, Plan::compile(topology, {Operation(99), Type::f16, 1}));
  FAILS(Code::invalid_argument, Plan::compile(topology, good, {Algorithm(100)}));
  FAILS(Code::invalid_rank, Plan::compile(topology, Request::broadcast(Type::f32, 3, 3)));
  FAILS(Code::invalid_shape, Request::all_gather_v(Type::f16, {}));
  FAILS(Code::invalid_shape, Request::all_to_all_v(Type::f16, {}));
  FAILS(Code::invalid_shape, Request::reduce_scatter_v(Type::f16, {}));
  FAILS(Code::invalid_shape, Plan::compile(topology, Request::all_to_all_v(Type::i8, {1, 2, 3})));
  FAILS(Code::invalid_shape, Plan::compile(topology, Request::all_gather_v(Type::i8, {1, 2})));
  FAILS(Code::overflow, Layout::make(Request::all_reduce(Type::f32, SIZE_MAX), 1));
  FAILS(Code::overflow, Layout::make(Request::all_gather(Type::i8, PTRDIFF_MAX), 2));
  FAILS(Code::overflow, Layout::make(Request::all_reduce(Type::i8, PTRDIFF_MAX), 3));
  FAILS(Code::invalid_rank, Layout::make(good, 0));
  FAILS(Code::invalid_rank, Layout::make(good, 129));
  FAILS(Code::invalid_argument, Plan::compile(topology, good, {Algorithm::ring, 0}));
  FAILS(Code::resource_limit, Plan::compile(topology, good, {Algorithm::automatic, 15}));
  FAILS(Code::resource_limit, Plan::compile(topology, good, {Algorithm::ring, 16, 3}));
  FAILS(Code::resource_limit, Plan::compile(topology, good, {Algorithm::ring, 128, 128, 4}));
  Options limits;
  limits.rank_bytes = 79;
  FAILS(Code::resource_limit, Plan::compile(topology, good, limits));
  limits.rank_bytes = 80;
  limits.total_bytes = 239;
  FAILS(Code::resource_limit, Plan::compile(topology, good, limits));
  limits.total_bytes++;
  limits.segment_limit = 1;
  auto only = Plan::compile(topology, good, limits);
  CHECK(only.algorithm() == Algorithm::pairwise);
  CHECK(only.candidates().back().feasible());
  CHECK(!only.candidates().front().feasible());
  CHECK(only.estimate().workspace_bytes == 240);
  FAILS(Code::invalid_argument, only.local(0).slot(1));
  FAILS(Code::invalid_rank, only.local(3));
  auto move = std::move(only);
  FAILS(Code::invalid_argument, only.verify());
  move.verify();
  auto empty = Request::all_reduce(Type::f16, 0);
  std::vector<Bytes> zero(3);
  verify(topology, empty, zero, zero, 1);
}

void structure() {
  for (Rank ranks : {2, 3, 5, 8, 11, 16, 31, 128}) {
    auto topology = network(ranks);
    auto request = Request::all_reduce(Type::f32, 3 * ranks + 1);
    auto ring = Plan::compile(topology, request, {Algorithm::ring});
    CHECK(ring.rounds().size() == 2 * (ranks - 1));
    CHECK(ring.segments().size() == ranks);
    for (const auto& round : ring.rounds()) {
      CHECK(round.count == ranks);
      std::vector<unsigned> sent(ranks), received(ranks);
      for (std::size_t i = 0; i < ranks; ++i) {
        const auto& transfer = ring.transfers()[i + round.first];
        ++sent[transfer.source];
        ++received[transfer.destination];
      }
      CHECK(sent == std::vector<unsigned>(ranks, 1) && sent == received);
    }
    CHECK(ring.estimate().payload_bytes == 2 * 16 * request.count * (ranks - 1));
    auto tree = Plan::compile(topology, request, {Algorithm::double_tree});
    CHECK(tree.segments().size() == 2);
    std::vector<unsigned> mask(ranks);
    for (const auto& task : tree.transfers()) {
      if (task.action == Action::combine) {
        mask[task.destination] |= 1 << task.segment;
      }
    }
    CHECK(std::find(mask.begin(), mask.end(), 3) == mask.end());
    auto grouped = Plan::compile(topology, request, {Algorithm::hierarchical});
    std::size_t cross = 0;
    for (const auto& task : grouped.transfers()) {
      cross += topology.group(task.source) != topology.group(task.destination);
    }
    CHECK(cross == 2 * grouped.segments().size() * (topology.groups().size() - 1));
  }
}

} // namespace

int main() {
  for (const auto type : types) {
    for (Rank ranks : {1, 2, 3, 5, 8}) {
      copies(ranks, type);
      for (auto reduction : reductions) {
        arithmetic(ranks, type, reduction);
      }
    }
  }
  shape_errors();
  structure();
  return done("collectives and plans");
}

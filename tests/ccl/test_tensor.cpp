// SPDX-License-Identifier: Apache-2.0
#include "check.hpp"
#include <aigpu/ccl/tensor.hpp>

#include <algorithm>
#include <numeric>

namespace {

using namespace suite;

// Slice and concatenate by row-major coordinates, independent of the
// planned memory map, stripe boundaries and selected rank order.
std::size_t count(const Shape& dimensions) {
  return std::accumulate(dimensions.begin(), dimensions.end(), std::size_t{1},
                         std::multiplies<std::size_t>());
}

std::size_t axis_index(std::size_t linear, const Shape& shape, std::size_t axis) {
  for (std::size_t i = shape.size(); --i > axis;) {
    linear /= shape[i];
  }
  return linear % shape[axis];
}

Bytes slice(const Bytes& data, std::size_t unit, const Shape& shape, std::size_t axis,
            std::size_t begin, std::size_t size) {
  Bytes result;
  for (std::size_t i = 0; i < data.size(); ++i) {
    const auto index = axis_index(i / unit, shape, axis);
    if (index >= begin && index < begin + size) {
      result.push_back(data[i]);
    }
  }
  return result;
}

Bytes concatenate(const std::vector<Bytes>& parts, std::size_t unit, const Shape& shape,
                  std::size_t axis, const Shape& lengths) {
  Bytes result(count(shape) * unit);
  std::vector<std::size_t> cursors(parts.size());
  for (std::size_t i = 0; i < result.size(); ++i) {
    const auto index = axis_index(i / unit, shape, axis);
    std::size_t begin = 0;
    Rank part = 0;
    while (index >= begin + lengths.at(part)) {
      begin += lengths[part++];
    }
    result[i] = parts.at(part).at(cursors[part]++);
  }
  for (Rank part = 0; part < parts.size(); ++part) {
    CHECK(parts[part].size() == cursors[part]);
  }
  return result;
}

void mapping(const TensorLayout& layout, const Bytes& data) {
  CHECK(layout.bytes() == data.size());
  CHECK(layout.shape().empty() ? data.empty() : true);
  auto packed = layout.pack({data.data(), data.size()});
  CHECK(layout.unpack({packed.data(), packed.size()}) == data);
  FAILS(Code::invalid_argument, layout.locate(packed.size()));
  FAILS(Code::invalid_shape, layout.pack({data.data(), data.size() + 1}));
  if (!packed.empty()) {
    FAILS(Code::invalid_argument, layout.unpack({nullptr, data.size()}));
  }
  std::vector<bool> seen(data.size());
  for (std::size_t i = 0; i < packed.size(); ++i) {
    const auto run = layout.locate(i);
    CHECK(run.bytes && run.bytes <= data.size() - i);
    CHECK(run.offset < data.size() && !seen[run.offset]);
    CHECK(data[run.offset] == packed[i]);
    seen[run.offset] = true;
    if (layout.contiguous()) {
      CHECK(run.offset == i && run.bytes == packed.size() - i);
    }
  }
}

void check(const TensorRequest& operation, Algorithm algorithm, const std::vector<Bytes>& inputs,
           const std::vector<Bytes>& outputs) {
  Options options;
  options.algorithm = algorithm;
  options.packet_bytes = 49;
  auto plan = TensorPlan::compile(network(inputs.size()), operation, options);
  const auto& layout = plan.layout();
  CHECK(layout.request().operation == operation.operation);
  CHECK(plan.request().shape == operation.shape);
  plan.plan().verify();
  auto results = execute(plan, inputs);
  CHECK(results.size() == outputs.size());
  std::vector<Bytes> expected_packed;
  std::vector<Bytes> packed;
  std::vector<Binding> buffers;
  auto actual = outputs;
  for (Rank rank = 0; rank < inputs.size(); ++rank) {
    CHECK(results[rank].bytes == outputs[rank]);
    const auto input = Input{inputs[rank].data(), inputs[rank].size()};
    const auto output = Input{outputs[rank].data(), outputs[rank].size()};
    packed.push_back(plan.input(rank).pack(input));
    expected_packed.push_back(plan.output(rank).pack(output));
    buffers.push_back({input, {actual[rank].data(), actual[rank].size()}});
    std::fill(actual[rank].begin(), actual[rank].end(), 225);
    if (algorithm == Algorithm::automatic) {
      mapping(plan.input(rank), inputs[rank]);
      mapping(plan.output(rank), outputs[rank]);
    }
  }
  auto wire = execute(plan.plan(), packed);
  for (Rank rank = 0; rank < wire.size(); ++rank) {
    CHECK(wire[rank].bytes == expected_packed[rank]);
  }
  auto stats = execute(plan, buffers);
  CHECK(actual == outputs);
  CHECK(stats.payload_bytes == plan.plan().estimate().payload_bytes);
}

void tensors(Type type, Algorithm algorithm, std::size_t axis) {
  constexpr Rank ranks = 4;
  Shape shape{2, 3, 7};
  const Shape lengths{3, 0, 2, 3};
  shape[axis] = 8;
  const auto unit = element_bytes(type);
  std::vector<Bytes> inputs;
  std::vector<float> sum(count(shape));
  for (Rank i = 0; i < ranks; ++i) {
    std::vector<float> values(count(shape));
    for (std::size_t j = 0; j < values.size(); ++j) {
      values[j] = static_cast<int>((j * 11 + i * 53) % 9) - 4;
      sum[j] += values[j];
    }
    inputs.push_back(encode(type, values));
  }
  auto full = encode(type, sum);
  auto fragments = [&](const Bytes& data, const Shape& widths) {
    std::vector<Bytes> result;
    std::size_t begin = 0;
    for (auto width : widths) {
      result.push_back(slice(data, unit, shape, axis, begin, width));
      begin += width;
    }
    CHECK(begin == shape[axis]);
    return result;
  };

  check(TensorRequest::all_reduce(type, shape), algorithm, inputs, std::vector<Bytes>(ranks, full));
  for (const auto& widths : {lengths, Shape{}}) {
    auto parts = fragments(full, widths.empty() ? Shape(ranks, 2) : widths);
    auto collect = TensorRequest::all_gather(type, shape, axis, widths);
    auto distribute = TensorRequest::reduce_scatter(type, shape, axis, widths);
    check(collect, algorithm, parts, std::vector<Bytes>(ranks, full));
    check(distribute, algorithm, inputs, parts);
    std::vector<Bytes> owner(ranks);
    owner[2] = full;
    collect.operation = Operation::gather;
    collect.root = 2;
    distribute.operation = Operation::scatter;
    distribute.root = 2;
    check(collect, algorithm, parts, owner);
    check(distribute, algorithm, owner, parts);
  }

  const Shape matrix{1, 2, 0, 0, 0, 1, 2, 0, 2, 3, 0, 0, 0, 0, 0, 0};
  shape[axis] = 0;
  const auto exchange = TensorRequest::all_to_all_v(type, shape, axis, matrix);
  std::vector<Bytes> shards;
  std::vector<std::vector<Bytes>> pieces;
  std::vector<Bytes> answers;
  for (Rank source = 0; source < ranks; ++source) {
    const auto first = matrix.begin() + source * ranks;
    const Shape widths(first, first + ranks);
    shape[axis] = std::accumulate(widths.begin(), widths.end(), std::size_t{0});
    Bytes data(count(shape) * unit);
    for (std::size_t i = 0; i < data.size(); ++i) {
      data[i] = static_cast<std::uint8_t>(source * 37 + i * 17);
    }
    pieces.push_back(fragments(data, widths));
    shards.push_back(data);
  }
  for (Rank destination = 0; destination < ranks; ++destination) {
    Shape widths;
    std::vector<Bytes> parts;
    for (Rank source = 0; source < ranks; ++source) {
      widths.push_back(matrix[source * ranks + destination]);
      parts.push_back(pieces[source][destination]);
    }
    shape[axis] = std::accumulate(widths.begin(), widths.end(), std::size_t{0});
    answers.push_back(concatenate(parts, unit, shape, axis, widths));
  }
  check(exchange, algorithm, shards, answers);
}

void endpoints() {
  const Shape dimensions{2, 4};
  const Type type = Type::i8;
  const Bytes source{1, 2, 3, 4, 7, 9, 47, 57};
  std::vector<Bytes> only{Bytes{}, source, Bytes{}};
  std::vector<Bytes> all(3, source);
  TensorRequest request{Operation::broadcast, type, dimensions};
  request.root = 1;
  check(request, Algorithm::ring, only, all);
  request.operation = Operation::reduce;
  request.reduction = Reduction::mean;
  check(request, Algorithm::double_tree, all, only);
  request.reduction = Reduction::sum;
  request.operation = Operation::send_receive;
  request.destination = 2;
  check(request, Algorithm::pairwise, only, {Bytes{}, Bytes{}, source});

  auto layout = TensorPlan::compile(network(3), TensorRequest::all_gather(type, {3, 6}, 1));
  CHECK(layout.input(1).shape() == Shape{3, 2});
  CHECK(layout.output(0).shape() == Shape{3, 6});
  CHECK(layout.output(0).stride_bytes() == 6);
  CHECK(layout.output(0).regions().size() == 3);
  auto moved = std::move(layout);
  FAILS(Code::invalid_argument, layout.plan());
  FAILS(Code::invalid_rank, moved.input(3));
  FAILS(Code::invalid_rank, moved.output(3));
  FAILS(Code::invalid_shape, Participant::begin(moved, 0, {}));
}

void invalid() {
  auto type = Type::f32;
  FAILS(Code::invalid_rank, TensorRequest::all_reduce(type, {1}).lower(0));
  FAILS(Code::invalid_shape, TensorRequest::all_reduce(type, {}).lower(1));
  FAILS(Code::invalid_shape, TensorRequest::all_gather(type, Shape(9, 1), 2).lower(1));
  FAILS(Code::invalid_shape, TensorRequest::all_gather(type, {4}, 1).lower(2));
  FAILS(Code::invalid_shape, TensorRequest::all_gather(type, {7}, 0).lower(2));
  FAILS(Code::invalid_shape, TensorRequest::reduce_scatter(type, {8}, 0, {1, 8}).lower(2));
  FAILS(Code::invalid_shape, TensorRequest::all_to_all_v(type, {1}, 0, {1}).lower(1));
  FAILS(Code::invalid_shape, TensorRequest::all_to_all_v(type, {0}, 0, {1}).lower(2));
  FAILS(Code::overflow, TensorRequest::all_reduce(type, {SIZE_MAX}).lower(1));
  FAILS(Code::overflow, TensorRequest::all_gather(type, {4, PTRDIFF_MAX, 4}, 2).lower(2));
  FAILS(Code::overflow, TensorRequest::all_gather(type, {3}, 0, {1, SIZE_MAX}).lower(2));
  const std::vector<Bytes> empty(4);
  check(TensorRequest::reduce_scatter(type, {0, 8, 11}, 1), Algorithm::automatic, empty, empty);
  check(TensorRequest::all_gather(type, {9, 0}, 1), Algorithm::ring, empty, empty);
}

} // namespace

int main() {
  endpoints();
  invalid();
  for (auto type : suite::types) {
    for (auto algorithm : suite::algorithms) {
      for (std::size_t axis = 0; axis < 3; ++axis) {
        tensors(type, algorithm, axis);
      }
    }
  }
  return suite::done("rank-major tensor axes");
}

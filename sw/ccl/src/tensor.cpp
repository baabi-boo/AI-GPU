// SPDX-License-Identifier: Apache-2.0
#include <aigpu/ccl/tensor.hpp>
#include "common.hpp"

#include <cstring>

namespace aigpu::ccl {
namespace {

using detail::add;
using detail::multiply;
using detail::require;

std::size_t product(const Shape& shape, std::size_t begin, std::size_t end) {
  std::size_t elements = 1;
  for (std::size_t i = begin; i < end; ++i) {
    elements = detail::addressable(multiply(elements, shape[i]));
  }
  return elements;
}

std::size_t total(const Shape& values) {
  std::size_t extent = 0;
  for (auto value : values) {
    extent = detail::addressable(add(extent, value));
  }
  return extent;
}

bool gathered(Operation op) {
  return op == Operation::all_gather || op == Operation::gather;
}

bool scattered(Operation op) {
  return op == Operation::reduce_scatter || op == Operation::scatter;
}

bool present(const TensorRequest& request, Rank rank, bool input) {
  switch (request.operation) {
  case Operation::reduce:
  case Operation::gather:
    return input || request.root == rank;
  case Operation::scatter:
  case Operation::broadcast:
    return !input || request.root == rank;
  case Operation::send_receive:
    return rank == (input ? request.root : request.destination);
  default:
    return true;
  }
}

// Return lengths of peer groups in rank order. A partitioned operand
// has just one group. Its replicated counterpart has all of them.
Shape groups(const TensorRequest& request, Rank ranks, Rank rank, bool input) {
  if (request.operation == Operation::all_to_all) {
    Shape widths;
    widths.reserve(ranks);
    for (Rank peer = 0; peer < ranks; ++peer) {
      const auto index = input ? rank * ranks + peer : peer * ranks + rank;
      widths.push_back(request.lengths[index]);
    }
    return widths;
  }
  auto width = request.shape[request.axis];
  if (!gathered(request.operation) && !scattered(request.operation)) {
    return {width};
  }
  if (input == gathered(request.operation)) {
    return {request.lengths.empty() ? width / ranks : request.lengths[rank]};
  }
  return request.lengths.empty() ? Shape(ranks, width / ranks) : request.lengths;
}

} // namespace

TensorRequest TensorRequest::all_reduce(Type type, Shape shape, Reduction reduction, Overflow overflow) {
  return {Operation::all_reduce, type, std::move(shape), 0, {}, reduction, overflow};
}

TensorRequest TensorRequest::all_gather(Type type, Shape shape, std::size_t axis, Shape lengths) {
  return {Operation::all_gather, type, std::move(shape), axis, std::move(lengths)};
}

TensorRequest TensorRequest::reduce_scatter(Type type, Shape shape, std::size_t axis, Shape lengths,
                                           Reduction reduction, Overflow overflow) {
  return {Operation::reduce_scatter, type, std::move(shape), axis, std::move(lengths),
          reduction, overflow};
}

TensorRequest TensorRequest::all_to_all_v(Type type, Shape shape, std::size_t axis, Shape lengths) {
  return {Operation::all_to_all, type, std::move(shape), axis, std::move(lengths)};
}

Request TensorRequest::lower(Rank ranks) const {
  detail::rank_count(ranks);
  require(!shape.empty() && shape.size() <= max_dimensions && axis < shape.size(),
          Code::invalid_shape, "invalid collective tensor rank or axis");
  for (auto extent : shape) {
    detail::addressable(extent);
  }
  const auto outer = product(shape, 0, axis);
  const auto inner = product(shape, axis + 1, shape.size());
  const auto per_unit = detail::addressable(multiply(outer, inner));
  const auto width = shape[axis];
  Request request{operation, type, 0, reduction, overflow, root, destination};
  if (operation == Operation::all_to_all) {
    require(!width && lengths.size() == ranks * ranks, Code::invalid_shape,
            "exchange needs zero axis placeholder and rank by rank counts");
  } else if (gathered(operation) || scattered(operation)) {
    if (lengths.empty()) {
      require(width % ranks == 0, Code::invalid_shape,
              "equal partitions must divide the tensor axis");
      request.count = multiply(width / ranks, per_unit);
    } else {
      require(lengths.size() == ranks && total(lengths) == width, Code::invalid_shape,
              "partition lengths must cover the tensor axis");
    }
  } else {
    require(!axis && lengths.empty(), Code::invalid_shape,
            "unexpected axis or lengths on a whole tensor collective");
    request.count = multiply(width, per_unit);
  }
  for (auto length : lengths) {
    request.counts.push_back(multiply(detail::addressable(length), per_unit));
  }
  request.validate(ranks);
  return request;
}

TensorLayout::TensorLayout(const TensorRequest& request, Rank ranks, Rank rank, bool input) {
  if (!present(request, rank, input)) {
    return;
  }
  const auto widths = groups(request, ranks, rank, input);
  const std::size_t axis = request.axis;
  shape_ = request.shape;
  shape_[axis] = total(widths);
  const auto rows = product(shape_, 0, axis);
  const auto columns = product(shape_, axis + 1, shape_.size());
  const auto unit = detail::addressable(multiply(columns, element_bytes(request.type)));
  stride_ = detail::addressable(multiply(shape_[axis], unit));
  bytes_ = detail::addressable(multiply(rows, stride_));
  if (!bytes_) {
    return;
  }
  std::size_t packed = 0;
  std::size_t cursor = 0;
  for (const auto width : widths) {
    if (!width) {
      continue;
    }
    const auto row = multiply(width, unit);
    regions_.push_back({packed, cursor, rows, row});
    packed = add(packed, multiply(row, rows));
    cursor = add(cursor, row);
  }
  detail::invariant(packed == bytes_ && cursor == stride_, "incomplete tensor mapping");
}

const Shape& TensorLayout::shape() const noexcept {
  return shape_;
}

std::size_t TensorLayout::bytes() const noexcept {
  return bytes_;
}

std::size_t TensorLayout::stride_bytes() const noexcept {
  return stride_;
}

const std::vector<Region>& TensorLayout::regions() const noexcept {
  return regions_;
}

bool TensorLayout::contiguous() const noexcept {
  return regions_.size() <= 1 || regions_.front().rows == 1;
}

Run TensorLayout::locate(std::size_t packed_offset) const {
  require(packed_offset < bytes_, Code::invalid_argument, "tensor byte outside extent");
  if (contiguous()) {
    return {packed_offset, bytes_ - packed_offset};
  }
  const auto after = std::upper_bound(regions_.begin(), regions_.end(), packed_offset,
                                      [](std::size_t offset, const Region& region) {
                                        return offset < region.packed_offset;
                                      });
  detail::invariant(after != regions_.begin(), "missing collective tensor region");
  const auto& region = *(after - 1);
  const auto local = packed_offset - region.packed_offset;
  const auto row = local / region.row_bytes;
  const auto column = local % region.row_bytes;
  detail::invariant(row < region.rows, "tensor mapping escapes peer region");
  return {row * stride_ + region.first_byte + column, region.row_bytes - column};
}

Bytes TensorLayout::pack(Input row_major) const {
  return rearrange(row_major, true);
}

Bytes TensorLayout::unpack(Input packed) const {
  return rearrange(packed, false);
}

Bytes TensorLayout::rearrange(Input source, bool pack) const {
  require(source.bytes == bytes_, Code::invalid_shape, "tensor mapping size mismatch");
  detail::end_address(source.data, bytes_);
  const auto* data = static_cast<const std::uint8_t*>(source.data);
  Bytes result(bytes_);
  for (std::size_t cursor = 0; cursor < bytes_;) {
    const auto run = locate(cursor);
    std::memcpy(result.data() + (pack ? cursor : run.offset),
                data + (pack ? run.offset : cursor), run.bytes);
    cursor += run.bytes;
  }
  return result;
}

namespace detail {

struct TensorProgram {
  TensorRequest request;
  Plan plan;
  std::vector<TensorLayout> inputs;
  std::vector<TensorLayout> outputs;
};

} // namespace detail

TensorPlan::TensorPlan(std::shared_ptr<const detail::TensorProgram> program)
    : program_(std::move(program)) {}

TensorPlan TensorPlan::compile(const Topology& topology, TensorRequest request, Options options) {
  const auto ranks = topology.size();
  auto plan = Plan::compile(topology, request.lower(ranks), options);
  std::vector<TensorLayout> inputs;
  std::vector<TensorLayout> outputs;
  inputs.reserve(ranks);
  outputs.reserve(ranks);
  for (Rank rank = 0; rank < ranks; ++rank) {
    inputs.push_back(TensorLayout(request, ranks, rank, true));
    outputs.push_back(TensorLayout(request, ranks, rank, false));
    const auto& expected = plan.layout().at(rank);
    detail::invariant(expected.input_bytes == inputs.back().bytes()
                      && expected.output_bytes == outputs.back().bytes(),
                      "tensor dimensions and collective storage disagree");
  }
  detail::TensorProgram program{std::move(request), std::move(plan),
                                std::move(inputs), std::move(outputs)};
  return TensorPlan(std::make_shared<detail::TensorProgram>(std::move(program)));
}

const detail::TensorProgram& TensorPlan::checked() const {
  require(program_ != nullptr, Code::invalid_argument, "empty tensor plan");
  return *program_;
}

const Plan& TensorPlan::plan() const {
  return checked().plan;
}

const TensorRequest& TensorPlan::request() const {
  return checked().request;
}

const TensorLayout& TensorPlan::input(Rank rank) const {
  detail::check_rank(rank, layout().ranks());
  return checked().inputs[rank];
}

const TensorLayout& TensorPlan::output(Rank rank) const {
  detail::check_rank(rank, layout().ranks());
  return checked().outputs[rank];
}

const Layout& TensorPlan::layout() const {
  return plan().layout();
}

} // namespace aigpu::ccl

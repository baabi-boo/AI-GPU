// SPDX-License-Identifier: Apache-2.0
#include "common.hpp"

namespace aigpu::ccl {

const char* name(Code code) noexcept {
  switch (code) {
  case Code::invalid_argument:
    return "invalid_argument";
  case Code::invalid_rank:
    return "invalid_rank";
  case Code::invalid_shape:
    return "invalid_shape";
  case Code::overflow:
    return "overflow";
  case Code::unsupported:
    return "unsupported";
  case Code::resource_limit:
    return "resource_limit";
  case Code::disconnected:
    return "disconnected";
  case Code::non_finite:
    return "non_finite";
  case Code::invalid_order:
    return "invalid_order";
  case Code::corrupt_message:
    return "corrupt_message";
  case Code::transport_error:
    return "transport_error";
  case Code::timeout:
    return "timeout";
  case Code::aborted:
    return "aborted";
  case Code::internal_error:
    return "internal_error";
  }
  return "unknown";
}

Error::Error(Code code, const std::string& message)
    : std::runtime_error(message)
    , code_(code) {}

Code Error::code() const noexcept {
  return code_;
}

const char* name(Type type) noexcept {
  switch (type) {
  case Type::f32:
    return "f32";
  case Type::f16:
    return "f16";
  case Type::bf16:
    return "bf16";
  case Type::e4m3fn:
    return "e4m3fn";
  case Type::e5m2:
    return "e5m2";
  case Type::i8:
    return "i8";
  }
  return "unknown";
}

const char* name(Reduction reduction) noexcept {
  switch (reduction) {
  case Reduction::sum:
    return "sum";
  case Reduction::product:
    return "product";
  case Reduction::minimum:
    return "minimum";
  case Reduction::maximum:
    return "maximum";
  case Reduction::mean:
    return "mean";
  }
  return "unknown";
}

const char* name(Operation operation) noexcept {
  switch (operation) {
  case Operation::all_reduce:
    return "all_reduce";
  case Operation::reduce:
    return "reduce";
  case Operation::broadcast:
    return "broadcast";
  case Operation::reduce_scatter:
    return "reduce_scatter";
  case Operation::all_gather:
    return "all_gather";
  case Operation::all_to_all:
    return "all_to_all";
  case Operation::scatter:
    return "scatter";
  case Operation::gather:
    return "gather";
  case Operation::send_receive:
    return "send_receive";
  }
  return "unknown";
}

const char* name(Algorithm algorithm) noexcept {
  switch (algorithm) {
  case Algorithm::automatic:
    return "automatic";
  case Algorithm::ring:
    return "ring";
  case Algorithm::double_tree:
    return "double_tree";
  case Algorithm::hierarchical:
    return "hierarchical";
  case Algorithm::pairwise:
    return "pairwise";
  }
  return "unknown";
}

std::size_t element_bytes(Type type) {
  switch (type) {
  case Type::f32:
    return 4;
  case Type::f16:
  case Type::bf16:
    return 2;
  case Type::e4m3fn:
  case Type::e5m2:
  case Type::i8:
    return 1;
  default:
    throw Error(Code::invalid_argument, "invalid element type");
  }
}

bool reduces(Operation operation) {
  switch (operation) {
  case Operation::all_reduce:
  case Operation::reduce:
  case Operation::reduce_scatter:
    return true;
  case Operation::broadcast:
  case Operation::all_gather:
  case Operation::all_to_all:
  case Operation::scatter:
  case Operation::gather:
  case Operation::send_receive:
    return false;
  default:
    throw Error(Code::invalid_argument, "invalid collective operation");
  }
}

Request Request::all_reduce(Type type, std::size_t count, Reduction reduction, Overflow overflow) {
  return {Operation::all_reduce, type, count, reduction, overflow};
}

Request Request::reduce(Type type, std::size_t count, Rank root, Reduction reduction, Overflow overflow) {
  return {Operation::reduce, type, count, reduction, overflow, root};
}

Request Request::broadcast(Type type, std::size_t count, Rank root) {
  Request request{Operation::broadcast, type, count};
  request.root = root;
  return request;
}

Request Request::reduce_scatter(Type type, std::size_t count, Reduction reduction, Overflow overflow) {
  return {Operation::reduce_scatter, type, count, reduction, overflow};
}

Request Request::reduce_scatter_v(Type type, std::vector<std::size_t> counts,
                                  Reduction reduction, Overflow overflow) {
  detail::require(!counts.empty(), Code::invalid_shape, "empty reduce-scatter vector");
  auto request = reduce_scatter(type, 0, reduction, overflow);
  request.counts = std::move(counts);
  return request;
}

Request Request::all_gather(Type type, std::size_t count) {
  return {Operation::all_gather, type, count};
}

Request Request::all_gather_v(Type type, std::vector<std::size_t> counts) {
  detail::require(!counts.empty(), Code::invalid_shape, "empty all-gather vector");
  auto request = all_gather(type, 0);
  request.counts = std::move(counts);
  return request;
}

Request Request::all_to_all(Type type, std::size_t count) {
  return {Operation::all_to_all, type, count};
}

Request Request::all_to_all_v(Type type, std::vector<std::size_t> counts) {
  detail::require(!counts.empty(), Code::invalid_shape, "empty all-to-all count matrix");
  auto request = all_to_all(type, 0);
  request.counts = std::move(counts);
  return request;
}

Request Request::scatter(Type type, std::size_t count, Rank root) {
  Request request{Operation::scatter, type, count};
  request.root = root;
  return request;
}

Request Request::gather(Type type, std::size_t count, Rank root) {
  Request request{Operation::gather, type, count};
  request.root = root;
  return request;
}

Request Request::send_receive(Type type, std::size_t count, Rank source, Rank destination) {
  Request request{Operation::send_receive, type, count};
  request.root = source;
  request.destination = destination;
  return request;
}

void Request::validate(Rank ranks) const {
  using detail::require;
  detail::rank_count(ranks);
  element_bytes(type);
  const bool reduction_requested = reduces(operation);
  require(reduction <= Reduction::mean && overflow <= Overflow::reject,
          Code::invalid_argument, "invalid reduction or overflow policy");
  require(reduction_requested || (reduction == Reduction::sum && overflow == Overflow::saturate),
          Code::invalid_argument, "arithmetic options on a copy collective");
  detail::check_rank(root, ranks);
  detail::check_rank(destination, ranks);
  switch (operation) {
  case Operation::reduce:
  case Operation::broadcast:
  case Operation::gather:
  case Operation::scatter:
  case Operation::send_receive:
    break;
  default:
    require(!root, Code::invalid_argument, "unexpected root rank");
    break;
  }
  require(operation == Operation::send_receive || !destination, Code::invalid_argument,
          "unexpected destination rank");
  if (!counts.empty()) {
    require(!count, Code::invalid_shape, "competing fixed and variable counts");
    const auto expected = operation == Operation::all_to_all ? ranks * ranks : ranks;
    require(counts.size() == expected, Code::invalid_shape, "wrong count vector length");
    require(operation == Operation::reduce_scatter || operation == Operation::all_gather
            || operation == Operation::all_to_all || operation == Operation::scatter
            || operation == Operation::gather, Code::invalid_shape,
            "variable counts unsupported for this operation");
  }
}

} // namespace aigpu::ccl

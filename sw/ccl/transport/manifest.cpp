// SPDX-License-Identifier: Apache-2.0
#include "protocol.hpp"

namespace aigpu::ccl::transport::internal {
namespace {

void topology(Encoder& record, const Topology& network) {
  record.u32(network.size());
  for (const auto& item : network.endpoints()) {
    record.u32(item.host);
    record.u32(item.device);
    record.u32(item.die);
    record.u32(item.partition);
  }
  record.extent(network.links().size());
  for (const auto& link : network.links()) {
    record.u32(link.from);
    record.u32(link.to);
    record.u32(static_cast<std::uint32_t>(link.profile.fabric));
    record.u32(link.profile.latency_ns);
    record.u32(link.profile.bytes_per_us);
    record.u32(link.port);
    record.u32(link.contention);
  }
}

void request(Encoder& record, const TensorRequest& value) {
  record.u32(static_cast<std::uint32_t>(value.operation));
  record.u32(static_cast<std::uint32_t>(value.type));
  record.u32(static_cast<std::uint32_t>(value.reduction));
  record.u32(static_cast<std::uint32_t>(value.overflow));
  record.u32(value.root);
  record.u32(value.destination);
  record.extent(value.axis);
  record.shape(value.shape);
  record.shape(value.lengths);
}

void segment(Encoder& record, const Segment& item) {
  record.u32(item.extent.source);
  record.u32(item.extent.destination);
  record.u64(item.extent.input_offset);
  record.u64(item.extent.output_offset);
  record.u64(item.extent.elements);
  record.u64(item.wire_bytes);
  record.u64(item.block);
  record.u64(item.stripe);
}

void transfer(Encoder& record, const Transfer& item) {
  record.extent(item.round);
  record.extent(item.segment);
  record.u32(item.source);
  record.u32(item.destination);
  record.u32(static_cast<std::uint32_t>(item.action));
}

} // namespace

std::shared_ptr<const ProgramData> describe(TensorPlan tensor, std::size_t limit) {
  require(limit && limit <= UINT32_MAX && limit <= PTRDIFF_MAX, Code::invalid_argument,
          "agreement budget must fit a positive frame length");
  const auto& plan = tensor.plan();
  const Rank ranks = plan.layout().ranks();
  Encoder record(limit);
  record.u32(1); // Tensor manifest schema.
  request(record, tensor.request());
  topology(record, plan.routes().topology());
  record.u32(static_cast<std::uint32_t>(plan.algorithm()));
  record.u64(plan.routes().sample_bytes());
  record.extent(plan.order().size());
  for (auto rank : plan.order()) {
    record.u32(rank);
  }
  // Compare the actual schedule. Equal element counts and algorithm
  // names alone cannot detect an axis swap or different packet cuts.
  record.extent(plan.segments().size());
  std::size_t largest = 0;
  for (const auto& item : plan.segments()) {
    segment(record, item);
  }
  Shape combined(ranks);
  std::size_t total = 0;
  record.extent(plan.transfers().size());
  for (const auto& item : plan.transfers()) {
    transfer(record, item);
    largest = std::max(largest, plan.segments()[item.segment].wire_bytes);
    if (item.action == Action::combine) {
      auto& value = combined[item.destination];
      const auto count = plan.segments()[item.segment].extent.elements;
      value = detail::add(value, count);
      total = detail::add(total, count);
    }
  }
  ProgramData data{std::move(tensor), std::move(record).finish(), largest,
                   std::move(combined), total};
  return std::make_shared<ProgramData>(std::move(data));
}

} // namespace aigpu::ccl::transport::internal

namespace aigpu::ccl::transport {

Program::Program(std::shared_ptr<const internal::ProgramData> state)
    : state_(std::move(state)) {}

Program Program::prepare(TensorPlan plan, std::size_t max_bytes) {
  return Program(internal::describe(std::move(plan), max_bytes));
}

const internal::ProgramData& Program::checked() const {
  detail::require(state_ != nullptr, Code::invalid_argument, "empty transport program");
  return *state_;
}

const TensorPlan& Program::tensor() const {
  return checked().tensor;
}

std::size_t Program::agreement_bytes() const {
  return checked().manifest.size();
}

std::size_t Program::largest_packet() const {
  return checked().largest_packet;
}

} // namespace aigpu::ccl::transport

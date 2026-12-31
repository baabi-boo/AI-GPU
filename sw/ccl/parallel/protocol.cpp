// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cstring>

namespace aigpu::ccl::mlp::detail {
namespace {

Bytes manifest(const Schedule& schedule, Backend backend) {
  // Little endian and IEEE binary32 are checked at compilation. Config
  // consists solely of contiguous 32-bit members, including the reserved
  // fields, so a byte comparison also distinguishes signed zero.
  static_assert(sizeof(Config) == 20 * sizeof(std::uint32_t));
  static_assert(std::has_unique_object_representations_v<std::uint32_t>);
  static_assert(std::is_trivially_copyable_v<Config>);
  Bytes bytes{'A', 'G', 'M', 'L', 'P', 0, 0, 1};
  auto append = [&](const auto& value) {
    const auto offset = bytes.size();
    bytes.resize(add(offset, sizeof(value)));
    std::memcpy(bytes.data() + offset, &value, sizeof(value));
  };
  append(static_cast<std::uint32_t>(backend));
  append(schedule.full.model().config);
  append(static_cast<std::uint32_t>(schedule.partitions.size()));
  append(schedule.strategy.owner);
  append(static_cast<std::uint32_t>(schedule.strategy.comparison_bytes));
  append(static_cast<std::uint64_t>(schedule.replicated));
  append(static_cast<std::uint64_t>(schedule.reduction.elements));
  for (const auto& shard : schedule.partitions) {
    append(static_cast<std::uint32_t>(shard.share.width));
  }
  return bytes;
}

void preflight(const transport::Communicator& comm, const Schedule& schedule,
               std::size_t manifest_bytes) {
  const auto limits = comm.limits();
  const auto chunks = std::min(schedule.replicated, schedule.strategy.comparison_bytes);
  const auto record = std::max(chunks, manifest_bytes);
  const auto ranks = std::size_t(comm.size());
  const auto directory = add(multiply(ranks, record), (ranks + 1) * sizeof(std::uint32_t));
  require(record <= limits.metadata_bytes && directory <= limits.gathered_bytes,
          Code::resource_limit, "MLP replica chunk or manifest exceeds metadata limits");
  const auto& program = schedule.reduction.program;
  require(program.largest_packet() <= limits.packet_bytes
          && program.agreement_bytes() <= limits.agreement_bytes,
          Code::resource_limit, "MLP reduction exceeds transport limits");
}

void record(Agreement& agreement, const transport::Traffic& traffic) {
  auto& total = agreement.traffic;
  total.sent_frames = add(total.sent_frames, traffic.sent_frames);
  total.received_frames = add(total.received_frames, traffic.received_frames);
  total.sent_bytes = add(total.sent_bytes, traffic.sent_bytes);
  total.received_bytes = add(total.received_bytes, traffic.received_bytes);
  total.sent_payload = add(total.sent_payload, traffic.sent_payload);
  total.received_payload = add(total.received_payload, traffic.received_payload);
  total.send_waits = add(total.send_waits, traffic.send_waits);
  total.receive_waits = add(total.receive_waits, traffic.receive_waits);
  ++agreement.rounds;
}

} // namespace

Protocol::Protocol(const transport::Communicator& comm, transport::Call call)
    : comm_(comm)
    , call_(call)
    , start_(Clock::now()) {
  // Reject a moved-from endpoint before establishing the abort guard.
  comm_.rank();
}

Protocol::~Protocol() {
  if (!finished_) {
    comm_.abort();
  }
}

transport::Call Protocol::remaining() const {
  require(call_.timeout.count() > 0 && call_.timeout <= std::chrono::hours(24),
          Code::invalid_argument, "MLP timeout must be in (0, 24 hours]");
  const auto left = start_ + call_.timeout - Clock::now();
  require(left > Clock::duration::zero(), Code::timeout, "MLP layer deadline exceeded");
  return {call_.tag, std::chrono::ceil<std::chrono::milliseconds>(left)};
}

void Protocol::compare(Input bytes, const char* mismatch) {
  const auto metadata = comm_.gather(bytes, remaining());
  invariant(metadata.records.size() == comm_.size(), "incomplete MLP metadata directory");
  for (const auto& item : metadata.records) {
    require(item.size() == bytes.bytes && std::memcmp(item.data(), bytes.data, bytes.bytes) == 0,
            Code::corrupt_message, mismatch);
  }
  record(agreement_, metadata.report.traffic);
}

const Partition& Protocol::agree(const Schedule& schedule, const Inputs& inputs, Backend backend) {
  require(comm_.size() == schedule.partitions.size(), Code::invalid_rank,
          "MLP plan requires a different communicator size");
  const auto& partition = schedule.at(comm_.rank());
  auto header = manifest(schedule, backend);
  preflight(comm_, schedule, header.size());
  validate(partition.plan, inputs);
  compare({header.data(), header.size()}, "ranks supplied incompatible MLP configurations");
  agreement_.manifest_bytes = header.size();

  // Check each field without keeping another complete replica in memory.
  // Never send the owner-only residual or any sharded parameter here.
  for (std::size_t i = 0; i < source_count; ++i) {
    const auto& field = partition.sources[i];
    if (field.placement != Placement::replicated) {
      continue;
    }
    const auto array = source(inputs, i);
    const auto* data = static_cast<const std::uint8_t*>(array.data);
    for (std::size_t offset = 0; offset < array.bytes;) {
      const auto bytes = std::min(schedule.strategy.comparison_bytes, array.bytes - offset);
      compare({data + offset, bytes}, "ranks supplied different replicated MLP inputs");
      offset += bytes;
    }
    agreement_.replicated_bytes = add(agreement_.replicated_bytes, array.bytes);
  }
  invariant(agreement_.replicated_bytes == schedule.replicated,
            "incomplete replicated MLP input comparison");
  return partition;
}

Report Protocol::finish(transport::Report reduction, Statistics global) {
  invariant(!global.saturated_elements, "unexpected saturation in strict MLP reduction");
  auto duration = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start_);
  finished_ = true;
  return {agreement_, reduction, global, static_cast<std::uint64_t>(duration.count())};
}

} // namespace aigpu::ccl::mlp::detail

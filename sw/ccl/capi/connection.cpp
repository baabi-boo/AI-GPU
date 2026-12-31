// SPDX-License-Identifier: Apache-2.0
#include "connection.hpp"

namespace aigpu::ccl::capi {

transport::Limits limits(const aigpuCclLimits* value) {
  if (!value) {
    return {};
  }
  const auto& item = required(value);
  require(item.struct_size == sizeof(item), Code::invalid_argument,
          "unrecognized collective transport limits layout");
  return {item.packet_bytes, item.agreement_bytes, item.metadata_bytes, item.gathered_bytes};
}

aigpuCclLimits limits(transport::Limits value) {
  return {sizeof(aigpuCclLimits), value.packet_bytes, value.agreement_bytes, value.metadata_bytes,
          value.gathered_bytes};
}

transport::Call parameters(const aigpuCclCall* value) {
  if (!value) {
    return {};
  }
  const auto& item = required(value);
  require(item.timeout_ms && item.timeout_ms <= AIGPU_CCL_MAX_TIMEOUT_MS,
          Code::invalid_argument, "collective deadline must be positive and at most 24 hours");
  return {item.tag, std::chrono::milliseconds(item.timeout_ms)};
}

aigpuCclReport report(const transport::Report& source) {
  const auto& traffic = source.traffic;
  return {source.epoch, source.sequence, source.tag, source.elapsed_ns,
          {traffic.sent_frames, traffic.received_frames, traffic.sent_bytes, traffic.received_bytes,
           traffic.sent_payload, traffic.received_payload, traffic.send_waits, traffic.receive_waits}};
}

} // namespace aigpu::ccl::capi

using namespace aigpu::ccl;
using namespace aigpu::ccl::capi;

std::uint32_t aigpuCclTransportVersion() {
  return AIGPU_CCL_TRANSPORT_VERSION;
}

aigpuCclStatus aigpuCclDefaultLimits(aigpuCclLimits* result) {
  return protect([&] { required(result) = limits(transport::Limits{}); });
}

aigpuCclStatus aigpuCclDefaultCall(aigpuCclCall* result) {
  return protect([&] {
    const transport::Call call;
    required(result) = {call.tag, static_cast<std::uint64_t>(call.timeout.count())};
  });
}

aigpuCclStatus aigpuCclOpenLocal(uint32_t size, uint64_t epoch, const aigpuCclLimits* options,
                                 size_t socket_bytes, aigpuCclWorld* world) {
  return protect([&] {
    auto& output = required(world);
    auto sessions = transport::Communicator::local(size, epoch, limits(options), socket_bytes);
    output = publish(std::make_shared<const decltype(sessions)>(std::move(sessions)));
  });
}

aigpuCclStatus aigpuCclLocalRank(aigpuCclWorld world, uint32_t rank, aigpuCclComm* comm) {
  return protect([&] {
    auto& output = required(comm);
    const auto sessions = lookup<World>(world);
    require(rank < sessions->size(), Code::invalid_rank, "collective local rank out of range");
    output = publish((*sessions)[rank]);
  });
}

aigpuCclStatus aigpuCclAttach(uint32_t rank, const int* descriptors, size_t size,
                              uint64_t epoch, const aigpuCclLimits* options, aigpuCclComm* comm) {
  return protect([&] {
    auto& output = required(comm);
    auto row = sequence(descriptors, size, max_ranks);
    output = publish(transport::Communicator::attach(rank, row, epoch, limits(options)));
  });
}

aigpuCclStatus aigpuCclGetComm(aigpuCclComm handle, aigpuCclCommInfo* info) {
  return connected(handle, [&](const auto& comm) {
    required(info) = {comm.rank(), comm.size(), comm.epoch(), limits(comm.limits())};
  });
}

aigpuCclStatus aigpuCclGetProgress(aigpuCclComm handle, aigpuCclProgress* progress) {
  return connected(handle, [&](const auto& comm) {
    const auto state = comm.progress();
    required(progress) = {state.completed, state.active, state.aborted};
  });
}

aigpuCclStatus aigpuCclAbort(aigpuCclComm handle) {
  return connected(handle, [](const auto& comm) { comm.abort(); });
}

aigpuCclStatus aigpuCclBarrier(aigpuCclComm handle, const aigpuCclCall* call,
                               aigpuCclReport* result) {
  return connected(handle, [&](const auto& comm) {
    optional_record(result);
    const auto outcome = comm.barrier(parameters(call));
    if (result) {
      *result = report(outcome);
    }
  });
}

aigpuCclStatus aigpuCclSplit(aigpuCclComm handle, uint64_t epoch, const uint32_t* color,
                             uint32_t key, const aigpuCclCall* call, aigpuCclSubgroup* subgroup) {
  return connected(handle, [&](const auto& comm) {
    auto& output = required(subgroup);
    std::optional<Rank> membership;
    if (color) {
      membership = required(color);
    }
    auto grouping = comm.split(epoch, membership, key, parameters(call));
    aigpuCclSubgroup result{};
    result.size = static_cast<Rank>(grouping.members.size());
    std::copy(grouping.members.begin(), grouping.members.end(), result.members);
    result.report = report(grouping.report);
    if (grouping.child) {
      result.child = publish(std::move(*grouping.child));
    }
    output = result;
  });
}

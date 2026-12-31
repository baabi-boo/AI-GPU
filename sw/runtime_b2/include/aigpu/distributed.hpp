// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/collective.hpp>
#include <aigpu/ccl/transport.hpp>

namespace aigpu::b2 {

/// Optional transactional result. Overall totals come from the group.
/// Socket traffic and elapsed time are local to this rank.
struct DistributedStats {
  CollectiveStats global;
  ccl::transport::Report local;
  std::uint64_t saturated_elements;

  static constexpr std::size_t bytes = 136;
  static DistributedStats read(const std::vector<std::uint8_t>& record);
};

/// Submit one rank to an independent B2 worker. Calls for a given
/// communicator require explicit sequencing. Deadline starts when
/// the command executes. Skipping a rank through cancellation or
/// dependency failure requires peer abort or deadline recovery.
Command distributed(ccl::transport::Communicator comm, ccl::transport::Program program,
                    RankBuffers buffers, ccl::transport::Call call = {}, Buffer stats = {});

Command distributed_views(ccl::transport::Communicator comm, ccl::transport::Program program,
                          RankTensors tensors, ccl::transport::Call call = {}, Buffer stats = {});

Command distributed_barrier(ccl::transport::Communicator comm, ccl::transport::Call call = {},
                            Buffer stats = {});

} // namespace aigpu::b2

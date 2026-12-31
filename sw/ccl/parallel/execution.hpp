// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "internal.hpp"
#include <aigpu/ccl/resident_mlp.hpp>

#include <functional>

namespace aigpu::ccl::mlp::detail {

struct Resources {
  native::Buffer frame;
  native::Buffer reports;
  native::Buffer outgoing;
};

/// Resolved once per prepared rank. The argument descriptor passed
/// to the device is also the one used to check every lane report.
struct Pass {
  using Verify = std::function<tensor::Metrics(const std::uint32_t*, const tensor::Metrics*)>;
  native::Launch launch;
  native::Buffer flags;
  native::Buffer metrics;
  std::size_t workers;
  Verify verify;
};

struct Sequence {
  std::vector<Pass> passes;
  std::size_t max_workers;
  std::size_t stores;
};

constexpr std::uint32_t lanes = 8;

Workspace measure(const Schedule& schedule, const Partition& partition,
                  const resident::RankPlan& rank, DeviceLimits limits);
Sequence prepare(const Partition& partition, native::Module module, const Resources& scratch,
                 std::size_t max_blocks, std::size_t staging_bytes);
void execute(const Sequence& sequence, const native::Queue& queue, Dispatch& dispatch,
             const Protocol& protocol);

void download(const native::Queue& queue, const native::Buffer& buffer, void* output);
void upload(const native::Queue& queue, const Partition& partition, const Resources& scratch,
            const Inputs& local, Dispatch& dispatch);
void stage(const native::Queue& queue, const Schedule& schedule, const Partition& partition,
           const Resources& scratch, const native::Buffer& separate, ResidentResult& output);
void expose(const Schedule& schedule, const resident::Result& reduced, ResidentResult& output);

} // namespace aigpu::ccl::mlp::detail

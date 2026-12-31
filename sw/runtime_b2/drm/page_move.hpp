// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/drm_page_move.hpp>

#include "program.hpp"

namespace aigpu::b2::drm::impl {

struct PageSchedule {
  std::shared_ptr<LeaseState> lease;
  std::vector<Program> programs;
  Cost cost;
};

struct PagePlan {
  PagePlan(Region destination, Region source, PacketLimits limits);

  void move(std::size_t to, std::size_t from, std::size_t bytes, bool reverse);
  void fill(std::uint64_t value);
  void emit(Assembly& out, std::uint32_t lane, std::size_t first, std::size_t count) const;

  std::shared_ptr<LeaseState> lease;
  Region destination;
  Region source;
  PacketLimits limits;
  PageCost cost;
  std::vector<PagePacket> packets;

private:
  std::uint64_t word_ = 0;
  bool managed_from_;
  bool managed_to_;
  bool alias_;
  PagePacket describe(std::size_t to, std::size_t from, std::size_t bytes, PacketKind kind) const;
  void add(PagePacket packet);
};

} // namespace aigpu::b2::drm::impl

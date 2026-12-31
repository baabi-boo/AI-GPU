// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "dispatch.hpp"

#include <aigpu/ccl/device_plan.hpp>

namespace aigpu::ccl::resident::detail {

using Table = std::vector<abi::Mapping>;

struct Placement {
  std::size_t incoming = 0;
  std::size_t mappings = 0;
  std::size_t reports = 0;
};

struct Projection {
  Projection(transport::Program program, Rank rank, Options options);

  transport::Program program;
  Rank rank;
  Options options;
  bool arithmetic;
  std::size_t scalar_bytes;
  std::size_t wire_bytes;
  Workspace storage;
  Work work;
  Placement placement;
  Table pack;
  Table publish;
};

Table mappings(const Projection& projection, Side side);
Location locate(const Projection& projection, Side side, std::size_t index);

} // namespace aigpu::ccl::resident::detail

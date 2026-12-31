// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "session.hpp"
#include <aigpu/ccl/process.hpp>

#include <sys/types.h>

namespace aigpu::ccl::transport::internal {

struct Child {
  Exit result{};
  Descriptor notifications;
  bool active = false;
};

void validate(const Worker& worker);
void start(Child& child, const Worker& worker, Rank rank, std::uint64_t epoch,
           const std::vector<int>& sockets);

} // namespace aigpu::ccl::transport::internal

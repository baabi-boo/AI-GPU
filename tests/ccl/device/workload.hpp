// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../check.hpp"

#include <aigpu/ccl/resident.hpp>
#include <aigpu/ccl/process.hpp>

namespace workload {

using namespace aigpu::ccl;
using namespace std::chrono_literals;
namespace b2 = aigpu::b2;
namespace vx = aigpu::b2::native;
using transport::Communicator;
using transport::Program;
using resident::RankPlan;

struct Session {
  Communicator comm;
  vx::Device device;
  vx::PagePool pool;
  vx::Queue queue;
  resident::Engine engine;
  std::size_t launches = 0;
  std::size_t exchanges = 0;
};

void smoke(Session& session);
void pair(Session& session);
void triple(Session& session);

} // namespace workload

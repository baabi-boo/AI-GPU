// SPDX-License-Identifier: Apache-2.0
#include "workload.hpp"
#include <VX_types.h>

#include <filesystem>
#include <iostream>
#include <unistd.h>

namespace workload {
namespace {

namespace fs = std::filesystem;
using transport::Job;

std::uint64_t read_counter(const vx::Device& device, std::uint32_t address) {
  std::uint64_t value = 0;
  CHECK(vx_device_mpm_query(device.handle(), VX_DCR_MPM_CLASS_CORE, address, UINT32_MAX,
                            &value) == VX_SUCCESS);
  return value;
}

int run(const std::string& mode, const std::string& path, const std::string& startup) {
  auto comm = Job::join(startup);
  auto device = vx::Device::open("simx");
  const auto image = vx::Image::read(path);
  auto module = device.load(image);
  auto pool = vx::PagePool(device, {4096, 65536, 1024 * 1024, 65536});
  auto queue = device.queue({b2::Priority::normal, true, 32, 192});
  Session session{comm, device, pool, queue, resident::Engine(module, pool)};
  CHECK(device.driver() == "simx" && module.entries().size() == 2);
  CHECK(module.kernel("main").entry().pc == image.base());
  CHECK(module.kernel("aigpu_ccl_resident_v1").entry().pc > image.base());
  CHECK(comm.barrier({11, 60s}).sequence == 1);
  if (mode == "pair") {
    pair(session);
  } else if (mode == "triple") {
    triple(session);
  } else {
    CHECK(mode == "smoke");
    smoke(session);
  }
  queue.finish();
  device.collect();
  CHECK(queue.stats().in_flight == 0 && !queue.stats().failed);
  CHECK(pool.stats().live_buffers == 0);
  CHECK(pool.trim() > 0);
  CHECK(session.launches > 0 && session.exchanges > 0);
  const auto cycles = read_counter(device, VX_CSR_MCYCLE);
  const auto instructions = read_counter(device, VX_CSR_MINSTRET);
  CHECK(cycles && instructions);
  comm.barrier({99, 120s});
  std::printf("resident %s rank=%u checks=%zu exchanges=%zu verified-launches=%zu "
              "sampled-core-cycles=%llu sampled-instructions=%llu PASS\n",
              mode.c_str(), comm.rank(), suite::checks.load(), session.exchanges,
              session.launches, static_cast<unsigned long long>(cycles),
              static_cast<unsigned long long>(instructions));
  return 0;
}

void launch(const std::string& self, const std::string& mode, Rank ranks, std::uint64_t epoch) {
  const auto path = fs::canonical("kernel.vxbin").string();
  char directory[] = "resident-workers-XXXXXX";
  CHECK(::mkdtemp(directory) != nullptr);
  const auto group = fs::canonical(directory);
  std::vector<transport::Worker> workers;
  for (Rank i = 0; i < ranks; ++i) {
    // SimX may emit driver diagnostics or memory statistics in cwd.
    const auto cwd = group / std::to_string(i);
    CHECK(fs::create_directory(cwd));
    workers.push_back({self, {"--worker", mode, path}, cwd.string()});
  }
  auto job = Job::launch(epoch, workers, 2048);
  const auto report = job.wait(270s);
  if (!report.success()) {
    for (const auto& item : report.workers) {
      std::fprintf(stderr, "worker %u in %s code=%d signal=%d\n", item.rank, mode.c_str(),
                   item.code, item.signal);
    }
  }
  CHECK(report.success());
  CHECK(report.workers.size() == ranks);
}

} // namespace
} // namespace workload

int main(int argc, char** argv) {
  try {
    if (argc == 5 && std::string(argv[1]) == "--worker") {
      return workload::run(argv[2], argv[3], argv[4]);
    }
    const auto self = std::filesystem::canonical(argv[0]).string();
    if (argc == 2 && std::string(argv[1]) == "--smoke") {
      workload::launch(self, "smoke", 2, 1001);
    } else {
      CHECK(argc == 1);
      workload::launch(self, "pair", 2, 1002);
      workload::launch(self, "triple", 3, 1003);
    }
    return suite::done("resident jobs");
  } catch (const std::exception& error) {
    std::cerr << "resident test failed in " << std::filesystem::current_path()
              << " " << error.what() << std::endl;
    return 1;
  }
}

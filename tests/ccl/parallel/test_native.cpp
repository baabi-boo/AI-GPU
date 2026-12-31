// SPDX-License-Identifier: Apache-2.0
#include "fixture.hpp"
#include <aigpu/ccl/process.hpp>
#include <aigpu/ccl/resident_mlp.hpp>
#include <VX_types.h>

#include <filesystem>
#include <iostream>

namespace parallel {
namespace {

namespace fs = std::filesystem;
namespace vx = aigpu::b2::native;
namespace b2 = aigpu::b2;
using mlp::Resident;
using transport::Job;

std::uint64_t counter(const vx::Device& device, std::uint32_t address) {
  std::uint64_t value = 0;
  CHECK(vx_device_mpm_query(device.handle(), VX_DCR_MPM_CLASS_CORE, address, UINT32_MAX,
                            &value) == VX_SUCCESS);
  return value;
}

struct Trial {
  Communicator comm;
  vx::Module module;
  vx::Queue queue;
  vx::PagePool pool;
  std::size_t ffn = 0;
  std::size_t ccl = 0;

  void compare(const Config& shape, Strategy split, std::size_t iterations) {
    const auto rank = comm.rank();
    auto model = Model::compile(network(comm.size()), shape, split);
    mlp::DeviceLimits limits;
    limits.max_blocks = 2;
    limits.reduction.lanes = 8;
    auto bound = Resident::prepare(model, rank, module, pool, queue, limits);
    CHECK(bound.model().ranks() == comm.size());
    CHECK(bound.rank() == rank && bound.queue().handle() == queue.handle());
    const auto workspace = bound.workspace();
    const auto share = model.share(rank);
    CHECK(workspace.frame == share.frame_bytes);
    CHECK(workspace.outgoing == model.reduction_elements() * 4);
    CHECK(workspace.private_results + workspace.outgoing == share.output_bytes);
    CHECK(workspace.total == workspace.frame + workspace.reports + workspace.outgoing
          + workspace.reduction + workspace.private_results);
    limits.bytes = workspace.total - 1;
    FAILS(Code::resource_limit, Resident::prepare(model, rank, module, pool, queue, limits));
    limits.max_blocks = 0;
    FAILS(Code::invalid_argument, Resident::prepare(model, rank, module, pool, queue, limits));
    FAILS(Code::invalid_rank, Resident::prepare(model, comm.size(), module, pool, queue));

    std::vector<mlp::ResidentResult> results;
    std::vector<Outputs> expected;
    for (std::size_t i = 0; i < iterations; ++i) {
      const auto full = generate(shape, 100 + i);
      const auto local = model.split(full, rank);
      auto host = model.host(comm, local, {201, 120s}, 3);
      close(host.tensors.result, model.reference(full).result);
      const auto before = comm.progress().completed;
      const auto q = queue.stats();
      auto actual = bound.run(comm, local, {202, 180s});
      const auto stats = queue.stats();
      const auto& dispatch = actual.dispatch;
      CHECK(dispatch.launches == share.passes);
      CHECK(dispatch.stores * 4 == share.output_bytes);
      CHECK(dispatch.underflows <= dispatch.zeros && dispatch.zeros <= dispatch.stores);
      CHECK(dispatch.peak > 0 && std::isfinite(dispatch.peak));
      CHECK(dispatch.upload_bytes == share.input_bytes);
      CHECK(dispatch.copied_bytes == share.output_bytes);
      CHECK(dispatch.workers >= dispatch.launches * 8);
      CHECK(dispatch.download_bytes == dispatch.workers * (4 + 48));
      const auto& collective = actual.collective.work;
      CHECK(collective.publish_elements == model.reduction_elements());
      CHECK(stats.launches - q.launches == dispatch.launches + collective.launches);
      CHECK(stats.host_to_device - q.host_to_device == dispatch.upload_bytes + collective.upload_bytes);
      CHECK(stats.device_to_host - q.device_to_host == dispatch.download_bytes + collective.download_bytes);
      CHECK(stats.device_to_device - q.device_to_device == dispatch.copied_bytes);
      CHECK(actual.output.size() == shape.rows * shape.output * 4);
      CHECK(pool.owns(actual.output));
      CHECK(actual.report.reduction.epoch == comm.epoch());
      report(model, rank, 202, before, actual.report);
      for (std::size_t j = 0; j < actual.gradients.size(); ++j) {
        const auto& slice = actual.gradients[j];
        CHECK(slice.size() == model.destination(rank, j).bytes());
        if (slice.size()) {
          CHECK(pool.owns(slice) && !actual.output.overlaps(slice));
        }
      }
      ffn += dispatch.launches;
      ccl += collective.launches;
      expected.push_back(std::move(host.tensors));
      results.push_back(std::move(actual));
      for (std::size_t j = 0; j < results.size(); ++j) {
        close(results[j].read(queue), expected[j]);
        if (j != i) {
          CHECK(!results[j].output.overlaps(results[i].output));
        }
      }
    }
  }

  void overflow() {
    const auto shape = minimal();
    const auto model = Model::compile(network(comm.size()), shape);
    auto bound = Resident::prepare(model, comm.rank(), module, pool, queue);
    auto local = model.split(generate(shape), comm.rank());
    local.operands[AIGPU_FFN_X][0] = 1e25f;
    local.operands[AIGPU_FFN_GATE][0] = 1e25f;
    local.operands[AIGPU_FFN_DOWN][0] = 1;
    const auto before = queue.stats().launches;
    FAILS(Code::overflow, bound.run(comm, local, {900, 180s}));
    CHECK(comm.progress().aborted);
    CHECK(queue.stats().launches == before + 2);
  }
};

int worker(const std::string& image, const std::string& startup) {
  auto comm = Job::join(startup);
  auto device = vx::Device::open("simx");
  auto module = device.load(vx::Image::read(image));
  auto queue = device.queue({b2::Priority::normal, true, 4, 719});
  auto pool = vx::PagePool(device, {4096, 65536, 2 * 1024 * 1024, 65536});
  Trial trial{comm, module, queue, pool};
  CHECK(comm.size() == 2);
  CHECK(module.entries().size() == 10);
  CHECK(comm.barrier({7, 60s}).sequence == 1);
  Strategy strategy;
  strategy.widths = {1, 4};
  strategy.owner = 1;
  strategy.collective.algorithm = Algorithm::ring;
  strategy.comparison_bytes = 11;
  trial.compare(training(), strategy, 2);
  auto shape = minimal();
  shape.rows = 1;
  shape.activation = AIGPU_FFN_GELU;
  trial.compare(shape, {}, 1);
  CHECK(queue.stats().launches == trial.ffn + trial.ccl);
  comm.barrier({8, 180s});
  trial.overflow();
  queue.finish();
  device.collect();
  CHECK(!pool.stats().live_buffers && !queue.stats().failed);
  CHECK(pool.trim() > 0);
  const auto cycles = counter(device, VX_CSR_MCYCLE);
  const auto instructions = counter(device, VX_CSR_MINSTRET);
  CHECK(cycles && instructions);
  std::printf("sharded MLP rank=%u checks=%zu FFN=%zu CCL=%zu rejected-FFN=2 "
              "sampled-cycles=%llu sampled-instructions=%llu PASS\n",
              comm.rank(), suite::checks.load(), trial.ffn, trial.ccl,
              static_cast<unsigned long long>(cycles),
              static_cast<unsigned long long>(instructions));
  return 0;
}

void launch(const std::string& self) {
  const auto path = fs::canonical("kernel.vxbin").string();
  char directory[] = "mlp-workers-XXXXXX";
  CHECK(::mkdtemp(directory));
  const auto group = fs::canonical(directory);
  std::vector<transport::Worker> workers;
  for (Rank rank = 0; rank < 2; ++rank) {
    const auto cwd = group / std::to_string(rank);
    CHECK(fs::create_directory(cwd));
    workers.push_back({self, {"--worker", path}, cwd.string()});
  }
  auto job = Job::launch(3945, workers, 2048);
  auto outcome = job.wait(650s);
  if (!outcome.success()) {
    for (const auto& exit : outcome.workers) {
      std::fprintf(stderr, "worker %u code=%d signal=%d\n", exit.rank, exit.code, exit.signal);
    }
  }
  CHECK(outcome.success() && outcome.workers.size() == 2);
}

} // namespace
} // namespace parallel

int main(int argc, char** argv) {
  try {
    if (argc == 4 && std::string(argv[1]) == "--worker") {
      return parallel::worker(argv[2], argv[3]);
    }
    CHECK(argc == 1);
    parallel::launch(std::filesystem::canonical(argv[0]).string());
    return suite::done("sharded FFN jobs");
  } catch (const std::exception& error) {
    std::cerr << std::filesystem::current_path() << " " << error.what() << std::endl;
    return 1;
  }
}

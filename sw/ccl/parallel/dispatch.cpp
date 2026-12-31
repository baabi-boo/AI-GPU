// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"
#include <aigpu_dnn/ffn/runner.hpp>

namespace aigpu::ccl::mlp::detail {
namespace {

constexpr auto bytes_per_worker = sizeof(std::uint32_t) + sizeof(tensor::Metrics);
static_assert(lanes % 2 == 0);

std::size_t worker_count(std::size_t tasks, std::size_t max_blocks) {
  const auto blocks = std::min(max_blocks, kernels::ceil_div(tasks, lanes));
  return multiply(blocks, std::size_t(lanes));
}

struct Demand {
  std::size_t max_blocks;
  std::size_t workers = 0;

  template <typename Operation>
  blas::device::Outcome run(const Operation& operation) {
    workers = std::max(workers, worker_count(operation.tasks(), max_blocks));
    return {};
  }
};

struct Resolver {
  Sequence sequence{};
  native::Module module;
  const Resources& scratch;
  std::size_t max_blocks;
  std::size_t staging_bytes;

  template <typename Operation>
  blas::device::Outcome run(const Operation& operation) {
    const auto program = ffn::invocation(operation);
    invariant(!program.whole_warp && program.items, "unsupported FFN dispatch specification");
    const auto workers = worker_count(program.items, max_blocks);
    const auto blocks = static_cast<std::uint32_t>(workers / lanes);
    const auto flags = scratch.reports.slice(0, workers * sizeof(std::uint32_t));
    const auto metrics = scratch.reports.slice(flags.size(), workers * sizeof(tensor::Metrics));

    tensor::Launch<Operation> args{};
    args.operation = operation;
    args.dispatch = {{flags.address(), flags.size()}, blocks, lanes};
    args.metrics = {metrics.address(), metrics.size()};
    check(args.check(), program.entry);
    require(sizeof(args) <= staging_bytes, Code::resource_limit,
            "native queue staging budget cannot hold FFN arguments");

    auto params = native::Params::copy(args);
    params.retain(scratch.frame, b2::Mode::read_write);
    params.retain(scratch.reports, b2::Mode::write);
    native::Geometry geometry{};
    geometry.grid.x = blocks;
    geometry.block.x = lanes;
    native::Launch dispatch(module.kernel(program.entry), geometry, std::move(params));
    Pass::Verify verify = [args, workers, name = program.entry](const std::uint32_t* flags,
                                                               const tensor::Metrics* metrics) {
      std::uint32_t failed = UINT32_MAX;
      tensor::Metrics total;
      auto status = args.collect({flags, workers}, {metrics, workers}, failed, total);
      if (status != Status::ok && failed < workers) {
        const auto action = std::string(name) + " worker " + std::to_string(failed);
        check(status, action.c_str());
      }
      check(status, name);
      return total;
    };
    sequence.passes.push_back({std::move(dispatch), flags, metrics, workers, std::move(verify)});
    sequence.max_workers = std::max(sequence.max_workers, workers);
    sequence.stores = add(sequence.stores, operation.elements());
    return {};
  }
};

void count(Dispatch& dispatch, const Pass& pass, const tensor::Metrics& metrics) {
  ++dispatch.launches;
  dispatch.workers = add(dispatch.workers, pass.workers);
  dispatch.download_bytes = add(dispatch.download_bytes, add(pass.flags.size(), pass.metrics.size()));
  dispatch.stores = add(dispatch.stores, static_cast<std::size_t>(metrics.elements));
  const auto& conversions = metrics.conversion;
  dispatch.underflows = add(dispatch.underflows, static_cast<std::size_t>(conversions.underflow));
  dispatch.zeros = add(dispatch.zeros, static_cast<std::size_t>(conversions.zeros));
  dispatch.peak = std::max(dispatch.peak, conversions.input_peak);
}

} // namespace

Workspace measure(const Schedule& schedule, const Partition& partition,
                  const resident::RankPlan& rank, DeviceLimits limits) {
  require(limits.max_blocks && limits.max_blocks <= 4096, Code::invalid_argument,
          "FFN block limit must be in [1, 4096]");
  require(limits.bytes && limits.bytes <= PTRDIFF_MAX, Code::invalid_argument,
          "invalid resident MLP byte limit");
  Demand demand{limits.max_blocks};
  const auto outcome = ffn::execute(demand, ffn::Data{partition.plan.model()});
  invariant(outcome.success() && demand.workers, "empty FFN device sequence");
  const auto& reduction = rank.workspace();
  invariant(reduction.input == schedule.reduction.bytes && reduction.input == reduction.output
            && reduction.output <= partition.plan.staging(), "incompatible FFN collective layout");
  Workspace result{};
  result.frame = partition.plan.capacity();
  result.reports = multiply(demand.workers, bytes_per_worker);
  result.outgoing = reduction.input;
  result.reduction = reduction.total;
  result.private_results = partition.plan.staging() - reduction.output;
  const auto scratch = add(add(result.frame, result.reports), result.outgoing);
  result.total = addressable(add(scratch, add(result.reduction, result.private_results)));
  require(result.total <= limits.bytes, Code::resource_limit,
          "resident FFN and reduction exceed device budget");
  return result;
}

Sequence prepare(const Partition& partition, native::Module module, const Resources& scratch,
                 std::size_t max_blocks, std::size_t staging_bytes) {
  ffn::Data data;
  const auto& frame = scratch.frame;
  check(ffn::Data::device(partition.plan, {frame.address(), frame.size()}, data),
        "resident FFN frame");
  Resolver resolver{{}, std::move(module), scratch, max_blocks, staging_bytes};
  const auto outcome = ffn::execute(resolver, data);
  auto& sequence = resolver.sequence;
  invariant(outcome.success() && sequence.passes.size() == partition.share.passes,
            "incomplete resident FFN dispatch list");
  invariant(sequence.max_workers * bytes_per_worker == scratch.reports.size()
            && sequence.stores * sizeof(float) == partition.plan.staging(),
            "resident FFN storage demand differs from compiled sequence");
  return std::move(sequence);
}

void execute(const Sequence& sequence, const native::Queue& queue, Dispatch& dispatch,
             const Protocol& protocol) {
  std::vector<std::uint32_t> flags(sequence.max_workers);
  std::vector<tensor::Metrics> metrics(sequence.max_workers);
  for (const auto& pass : sequence.passes) {
    protocol.remaining();
    // A worker with no assigned items must still issue a completion
    // and a zero record. Poison both arrays before every invocation.
    queue.fill(pass.flags, 0).wait();
    queue.fill(pass.metrics, 0xff).wait();
    queue.launch(pass.launch).wait();
    download(queue, pass.flags, flags.data());
    download(queue, pass.metrics, metrics.data());
    count(dispatch, pass, pass.verify(flags.data(), metrics.data()));
  }
  invariant(dispatch.stores == sequence.stores && dispatch.launches == sequence.passes.size(),
            "incomplete FFN dispatch coverage");
}

} // namespace aigpu::ccl::mlp::detail

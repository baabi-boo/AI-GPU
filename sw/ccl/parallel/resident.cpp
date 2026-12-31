// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"

#include <mutex>

namespace aigpu::ccl::mlp {

struct Resident::State {
  State(Model model, Rank rank, native::PagePool pool, Workspace workspace,
        detail::Resources scratch, detail::Sequence sequence, resident::Prepared reduction)
      : model(std::move(model))
      , rank(rank)
      , pool(std::move(pool))
      , workspace(workspace)
      , scratch(std::move(scratch))
      , sequence(std::move(sequence))
      , reduction(std::move(reduction)) {
  }

  const Model model;
  const Rank rank;
  const native::PagePool pool;
  const Workspace workspace;
  const detail::Resources scratch;
  const detail::Sequence sequence;
  const resident::Prepared reduction;
  std::mutex gate;
};

Resident Resident::prepare(Model model, Rank rank, native::Module module, native::PagePool pool,
                           native::Queue queue, DeviceLimits limits) {
  const auto& schedule = detail::Access::schedule(model);
  const auto& partition = schedule.at(rank);
  const auto device = queue.device();
  detail::require(device.handle() == pool.device().handle(), Code::invalid_argument,
                  "resident MLP queue and allocator belong to different devices");
  detail::require(device.capabilities().threads == detail::lanes, Code::unsupported,
                  "resident MLP requires eight lanes per warp");
  resident::Engine engine(module, pool);
  auto plan = resident::RankPlan::compile(schedule.reduction.program, rank, limits.reduction);
  const auto space = detail::measure(schedule, partition, plan, limits);
  detail::Resources scratch{pool.allocate(space.frame), pool.allocate(space.reports),
                            pool.allocate(space.outgoing)};
  auto sequence = detail::prepare(partition, std::move(module), scratch,
                                  limits.max_blocks, queue.options().staging_bytes);
  auto reduction = engine.prepare(std::move(queue), std::move(plan));
  return Resident(std::make_shared<State>(std::move(model), rank, std::move(pool), space,
                                          std::move(scratch), std::move(sequence),
                                          std::move(reduction)));
}

Resident::Resident(std::shared_ptr<State> state)
    : state_(std::move(state)) {
}

Resident::State& Resident::checked() const {
  detail::require(bool(state_), Code::invalid_argument, "empty resident MLP binding");
  return *state_;
}

Model Resident::model() const {
  return checked().model;
}

Rank Resident::rank() const {
  return checked().rank;
}

Workspace Resident::workspace() const {
  return checked().workspace;
}

native::Queue Resident::queue() const {
  return checked().reduction.queue();
}

ResidentResult Resident::run(const transport::Communicator& comm, const Inputs& local,
                             transport::Call call) const {
  auto& state = checked();
  std::unique_lock<std::mutex> lock(state.gate, std::try_to_lock);
  detail::require(lock.owns_lock(), Code::invalid_order, "resident MLP binding already in use");
  detail::Protocol protocol(comm, call);
  detail::require(comm.rank() == state.rank, Code::invalid_rank,
                  "resident MLP binding requested on a different rank");
  const auto& schedule = detail::Access::schedule(state.model);
  const auto& partition = protocol.agree(schedule, local, detail::Backend::resident);
  auto stream = state.reduction.queue();
  ResidentResult output{};
  native::Buffer separate;
  if (state.workspace.private_results) {
    separate = state.pool.allocate(state.workspace.private_results);
  }
  detail::upload(stream, partition, state.scratch, local, output.dispatch);
  detail::execute(state.sequence, stream, output.dispatch, protocol);
  detail::stage(stream, schedule, partition, state.scratch, separate, output);
  const auto reduced = state.reduction.run(comm, state.scratch.outgoing, protocol.remaining());
  detail::expose(schedule, reduced, output);
  output.collective = reduced.counters;
  output.report = protocol.finish(reduced.receipt.report, reduced.receipt.global);
  return output;
}

} // namespace aigpu::ccl::mlp

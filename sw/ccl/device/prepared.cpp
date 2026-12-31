// SPDX-License-Identifier: Apache-2.0
#include "execution.hpp"
#include "../src/common.hpp"

#include <mutex>

namespace aigpu::ccl::resident {

struct Prepared::State {
  State(RankPlan plan, native::Queue queue, native::Kernel kernel, native::PagePool pool)
      : plan(std::move(plan))
      , queue(std::move(queue))
      , kernel(std::move(kernel))
      , pool(std::move(pool)) {
    const native::WaitList none;
    detail::Execution bootstrap(scratch, this->plan, this->queue, this->kernel,
                                this->pool, {}, none);
    bootstrap.provision();
  }

  const RankPlan plan;
  const native::Queue queue;
  const native::Kernel kernel;
  const native::PagePool pool;
  std::mutex mutex;
  detail::Scratch scratch;
};

Prepared Engine::prepare(native::Queue queue, RankPlan plan) const {
  return Prepared(std::make_shared<Prepared::State>(std::move(plan), std::move(queue),
                                                     kernel_, pool_));
}

Prepared::Prepared(std::shared_ptr<State> state)
    : state_(std::move(state)) {}

Prepared::State& Prepared::checked() const {
  ccl::detail::require(state_ != nullptr, Code::invalid_argument, "empty resident binding");
  return *state_;
}

RankPlan Prepared::plan() const {
  return checked().plan;
}

Work Prepared::work() const {
  const auto& plan = checked().plan;
  auto work = plan.work();
  work.upload_bytes -= plan.workspace().mappings;
  return work;
}

native::Queue Prepared::queue() const {
  return checked().queue;
}

Result Prepared::run(const transport::Communicator& comm, native::Buffer input,
                     transport::Call call, const native::WaitList& after) const {
  auto& state = checked();
  std::unique_lock<std::mutex> hold(state.mutex, std::try_to_lock);
  ccl::detail::require(hold.owns_lock(), Code::invalid_order, "resident binding already in use");
  detail::Execution execution(state.scratch, state.plan, state.queue, state.kernel, state.pool,
                              std::move(input), after);
  const auto receipt = comm.drive(state.plan.program(), execution, call);
  return execution.result(receipt);
}

} // namespace aigpu::ccl::resident

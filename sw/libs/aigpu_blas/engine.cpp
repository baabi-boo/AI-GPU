// SPDX-License-Identifier: Apache-2.0
#include "engine.hpp"

#include <algorithm>
#include <utility>

namespace aigpu::blas::device {

Outcome Engine::create(Context context, uint32_t max_blocks,
                       bool collect_metrics, Engine& result) {
  if (!max_blocks) {
    return {Status::invalid_shape, Stage::validate};
  }
  size_t flag_bytes;
  size_t metrics_bytes;
  if (max_blocks > UINT32_MAX / wmma::warp_size
      || !kernels::checked_mul(max_blocks * wmma::warp_size, sizeof(uint32_t), flag_bytes)
      || !kernels::checked_mul(max_blocks * wmma::warp_size, sizeof(Metrics), metrics_bytes)) {
    return {Status::overflow, Stage::validate};
  }
  Outcome outcome = wmma::detail::capabilities(context);
  if (!outcome.success()) {
    return outcome;
  }
  auto state = std::make_unique<State>();
  state->context = context;
  state->blocks = max_blocks;
  outcome = state->reports.allocate(context, flag_bytes);
  if (!outcome.success()) {
    return outcome;
  }
  if (collect_metrics) {
    outcome = state->statistics.allocate(context, metrics_bytes);
    if (!outcome.success()) {
      return outcome;
    }
    state->readback.resize(max_blocks * wmma::warp_size);
  }
  result.state_ = std::move(state);
  return {};
}

Context Engine::context() const {
  return state_ ? state_->context : Context{};
}

uint32_t Engine::max_blocks() const {
  return state_ ? state_->blocks : 0;
}

bool Engine::collecting() const {
  return state_ && !state_->readback.empty();
}

size_t Engine::resolved() const {
  return state_ ? state_->entries.size() : 0;
}

Outcome Engine::prepare(Invocation program, kernels::Dispatch& dispatch, Buffer& metrics) const {
  if (!program.items || !program.entry || !program.entry[0]) {
    return {Status::invalid_argument, Stage::validate};
  }
  size_t demand = program.whole_warp ? program.items
                                     : kernels::ceil_div(program.items, wmma::warp_size);
  uint32_t blocks = static_cast<uint32_t>(std::min<size_t>(state_->blocks, demand));
  dispatch = {state_->reports.buffer(), blocks, wmma::warp_size};
  metrics = state_->statistics.buffer();
  return {};
}

Outcome Engine::resolve(Invocation program, wmma::detail::Entry*& entry) {
  auto item = state_->entries.find(program.entry);
  if (item == state_->entries.end()) {
    auto resolved = std::make_unique<wmma::detail::Entry>();
    Outcome outcome = resolved->resolve(state_->context, program.entry);
    if (!outcome.success()) {
      return outcome;
    }
    item = state_->entries.emplace(program.entry, std::move(resolved)).first;
  }
  entry = item->second.get();
  return {};
}

Outcome convert(Engine& engine, const Arena& source, size_t from, Arena& destination,
                size_t to, Metrics* metrics) {
  vx_device_h device = engine.context().device;
  if (!device || device != source.device() || device != destination.device()) {
    return {Status::invalid_argument, Stage::validate};
  }
  tensor::Convert operation;
  Status status = source.view(from, operation.input);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  status = destination.view(to, operation.output, Access::writable);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  return engine.run(operation, metrics);
}

} // namespace aigpu::blas::device

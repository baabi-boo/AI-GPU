// SPDX-License-Identifier: Apache-2.0
#include "internal.hpp"

#include <cfenv>
#include <chrono>
#include <cstring>

namespace aigpu::ccl::owner {

namespace {

using Clock = std::chrono::steady_clock;

void active(const Batch& batch) {
  require(!batch.progress.aborted, AIGPU_CCL_ABORTED, "owner scan failed, cancel the token");
}

void rounding(const Options& options, const Shape& shape) {
  if (options.backend == AIGPU_CCL_OWNER_HOST && shape.metric == AIGPU_CCL_OWNER_COSINE) {
    require(std::fegetround() == FE_TONEAREST, AIGPU_CCL_UNSUPPORTED,
            "cosine requires round to nearest, ties to even");
  }
}

abi::Job describe(const Batch& batch, uint32_t rows) {
  const auto& shape = batch.shape;
  abi::Job job{};
  job.schema = batch.layout.schema();
  job.metric = shape.metric;
  job.width = shape.width;
  job.count = shape.queries;
  job.capacity = batch.plan.capacity;
  job.blocked = shape.exclusions;
  job.padding = shape.padding;
  job.start = shape.first;
  job.stop = shape.first + shape.owned;
  job.first = batch.progress.next;
  job.rows = rows;
  job.iteration = batch.progress.pushes;
  return job;
}

void local(abi::Job job, const void* tile, Storage& storage) {
  job.queries = reinterpret_cast<uintptr_t>(storage.queries.data());
  job.values = reinterpret_cast<uintptr_t>(tile);
  job.exclusions = reinterpret_cast<uintptr_t>(storage.exclusions.data());
  job.cursors = reinterpret_cast<uintptr_t>(storage.cursors.data());
  job.output = reinterpret_cast<uintptr_t>(storage.reply.data());
  for (uint32_t i = 0; i < job.count; ++i) {
    abi::compute(job, i);
    require(storage.cursors[i].issue == abi::Issue::success, AIGPU_CCL_INTERNAL_ERROR,
            "local owner scan rejected its cursor");
  }
}

void destinations(Pair* result, uint64_t pairs, Receipt* receipt) {
  span(result, pairs, "invalid reply buffer");
  output(receipt, "invalid receipt buffer");
  if (pairs) {
    auto start = reinterpret_cast<uintptr_t>(result);
    auto report = reinterpret_cast<uintptr_t>(receipt);
    argument(start + pairs * sizeof(Pair) <= report || report + sizeof(Receipt) <= start,
             "receipt overlaps reply");
  }
}

} // namespace

Engine::Engine(const Options& options)
    : limits_(options) {
  validate(options);
#ifdef AIGPU_CCL_OWNER_NATIVE
  if (options.backend == AIGPU_CCL_OWNER_SIMX) {
    executor_ = simulator(options);
  }
#endif
  require((options.backend == AIGPU_CCL_OWNER_SIMX) == bool(executor_),
          AIGPU_CCL_UNSUPPORTED, "requested executor not available");
  limits_.image = nullptr;
}

Plan Engine::plan(const Shape& shape, Layout layout) const {
  return estimate(limits_, shape, layout);
}

uint64_t Engine::begin(const Shape& shape, const TypedInput& input, Layout layout) {
  std::lock_guard<std::mutex> lock(mutex_);
  require(!batch_, AIGPU_CCL_INVALID_ORDER, "a scan is already active");
  require(serial_ != UINT64_MAX, AIGPU_CCL_RESOURCE_LIMIT, "owner token namespace exhausted");
  auto pending = std::make_unique<Batch>();
  pending->shape = shape;
  pending->layout = layout;
  pending->plan = plan(shape, layout);
  rounding(limits_, shape);
  pending->storage = snapshot(shape, pending->plan, input, layout);
  pending->progress = {shape.first, pending->plan.scan_rows, 0, 0};
  pending->receipt.backend = limits_.backend;
  pending->receipt.block_threads = limits_.block_threads;
  if (executor_ && pending->plan.pairs) {
    executor_->prepare(pending->storage, pending->plan, layout, pending->receipt);
  }
  batch_ = std::move(pending);
  return ++serial_;
}

Batch& Engine::lookup(uint64_t token) const {
  require(batch_ && token == serial_, AIGPU_CCL_INVALID_HANDLE, "invalid or retired owner token");
  return *batch_;
}

void Engine::push(uint64_t token, uint32_t first, uint32_t rows, uint32_t table_type,
                  const void* values, uint64_t bytes) {
  std::lock_guard<std::mutex> lock(mutex_);
  auto& batch = lookup(token);
  auto& state = batch.progress;
  active(batch);
  require(first == state.next, AIGPU_CCL_INVALID_ORDER, "tile does not start at next owner row");
  require(rows && rows <= state.remaining && rows <= batch.plan.maximum_tile,
          AIGPU_CCL_INVALID_SHAPE, "invalid tile row count");
  argument(table_type == static_cast<uint32_t>(batch.layout.table), "unexpected tile type");
  validate_matrix(values, bytes, uint64_t{rows} * batch.shape.width, batch.layout.table);
  rounding(limits_, batch.shape);

  // Input errors leave a healthy prefix. Once execution starts, a
  // failure can have changed any subset of per-query accumulators.
  state.aborted = 1;
  auto job = describe(batch, rows);
  auto begin = Clock::now();
  if (executor_) {
    executor_->push(job, values, static_cast<std::size_t>(bytes), batch.receipt);
  } else {
    local(job, values, batch.storage);
  }
  auto elapsed = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - begin);
  batch.receipt.execution_ns += elapsed.count();
  ++state.pushes;
  state.next += rows;
  state.remaining -= rows;
  state.aborted = 0;
}

Progress Engine::inspect(uint64_t token) const {
  std::lock_guard<std::mutex> lock(mutex_);
  return lookup(token).progress;
}

void Engine::reset() noexcept {
  if (executor_) {
    executor_->clear();
  }
  batch_.reset();
}

void Engine::cancel(uint64_t token) {
  std::lock_guard<std::mutex> lock(mutex_);
  lookup(token);
  reset();
}

void Engine::finish(uint64_t token, Pair* result, uint64_t pairs, Receipt* receipt) {
  std::lock_guard<std::mutex> lock(mutex_);
  auto& batch = lookup(token);
  active(batch);
  require(!batch.progress.remaining, AIGPU_CCL_INVALID_ORDER, "missing owner tiles");
  argument(pairs == batch.plan.pairs, "candidate capacity does not match plan");
  destinations(result, pairs, receipt);
  batch.progress.aborted = 1;
  auto& info = batch.receipt;
  info.pushes = batch.progress.pushes;
  if (executor_ && pairs) {
    executor_->finish(batch.storage, info);
  }
  validate_result(batch.shape, batch.plan, batch.storage, info);
  if (pairs) {
    std::memcpy(result, batch.storage.reply.data(), pairs * sizeof(Pair));
  }
  *receipt = info;
  reset();
}

} // namespace aigpu::ccl::owner

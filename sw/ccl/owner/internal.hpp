// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "job.hpp"

#include <algorithm>
#include <cstddef>
#include <memory>
#include <mutex>
#include <vector>

namespace aigpu::ccl::owner {

using Shape = aigpuCclOwnerShape;
using Options = aigpuCclOwnerOptions;
using Input = aigpuCclOwnerInput;
using TypedInput = aigpuCclOwnerTypedInput;
using Layout = abi::Layout;
using Pair = aigpuCclOwnerPair;
using Receipt = aigpuCclOwnerReceipt;
using Plan = aigpuCclOwnerPlan;
using Progress = aigpuCclOwnerProgress;

struct Fault {
  aigpuCclStatus status;
  const char* message;
};

inline void require(bool condition, aigpuCclStatus code, const char* message) {
  if (!condition) {
    throw Fault{code, message};
  }
}

inline void argument(bool condition, const char* message) {
  require(condition, AIGPU_CCL_INVALID_ARGUMENT, message);
}

template <typename T>
inline void span(const T* values, uint64_t count, const char* name) {
  if (!count) {
    return;
  }
  auto address = reinterpret_cast<uintptr_t>(values);
  argument(address && !(address % alignof(T)) && count <= PTRDIFF_MAX / sizeof(T)
             && count <= (UINTPTR_MAX - address) / sizeof(T), name);
}

template <typename T>
inline void output(T* value, const char* name) {
  span(value, 1, name);
}

struct Bounds {
  uint32_t first;
  uint32_t stop;
};

struct Storage {
  std::vector<uint8_t> queries;
  std::vector<uint32_t> exclusions;
  std::vector<Bounds> bounds;
  std::vector<abi::Cursor> cursors;
  std::vector<Pair> reply;
};

void validate(const Options& options);
Plan estimate(const Options& options, const Shape& shape, Layout layout);
void validate_matrix(const void* values, uint64_t bytes, uint64_t elements, Type type);
Storage snapshot(const Shape& shape, const Plan& plan, const TypedInput& input, Layout layout);
void validate_result(const Shape& shape, const Plan& plan, const Storage& storage, Receipt& receipt);

/// An executor owns at most one query batch. Setup either leaves
/// complete resident inputs or unwinds its private allocations.
class Executor {
public:
  virtual ~Executor() = default;
  virtual void prepare(const Storage& storage, const Plan& plan, Layout layout, Receipt& result) = 0;
  virtual void push(abi::Job job, const void* tile, std::size_t bytes, Receipt& result) = 0;
  virtual void finish(Storage& storage, Receipt& result) = 0;
  virtual void clear() noexcept = 0;
};

#ifdef AIGPU_CCL_OWNER_NATIVE
std::unique_ptr<Executor> simulator(const Options& options);
#endif

struct Batch {
  Shape shape;
  Layout layout;
  Plan plan;
  Storage storage;
  Receipt receipt;
  Progress progress;
};

/// C calls synchronize on the engine. A successfully completed batch
/// cannot be consumed a second time, including after starting another.
class Engine {
public:
  explicit Engine(const Options& options);

  Plan plan(const Shape& shape, Layout layout) const;
  uint64_t begin(const Shape& shape, const TypedInput& input, Layout layout);
  void push(uint64_t token, uint32_t first, uint32_t rows, uint32_t table_type,
            const void* tile, uint64_t bytes);
  Progress inspect(uint64_t token) const;
  void cancel(uint64_t token);
  void finish(uint64_t token, Pair* result, uint64_t pairs, Receipt* receipt);

private:
  Batch& lookup(uint64_t token) const;
  void reset() noexcept;

  mutable std::mutex mutex_;
  Options limits_;
  std::unique_ptr<Executor> executor_;
  std::unique_ptr<Batch> batch_;
  uint64_t serial_ = 0;
};

} // namespace aigpu::ccl::owner

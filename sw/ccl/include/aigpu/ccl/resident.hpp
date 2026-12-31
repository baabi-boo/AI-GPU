// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/device_plan.hpp>
#include <aigpu/ccl/driver.hpp>
#include <aigpu/native_pool.hpp>

namespace aigpu::ccl::resident {

namespace native = b2::native;

/// Actual commands issued during a successful execution. Transfer bytes
/// count queue reads and writes including report and mapping records.
/// Launch durations use host queue timestamps, never simulated cycles.
struct Counters {
  Work work;
  bool profiled;
  std::uint64_t launch_ns;

  static constexpr std::size_t bytes = 88;
  static Counters read(const Bytes& data);
};

struct Result {
  /// A separate pool lease available immediately. Empty for ranks
  /// with no output, including a zero-element shard.
  native::Buffer output;
  transport::Receipt receipt;
  Counters counters;
};

/// Persistent mapping tables and scratch storage for one rank. The
/// output lease of each successful run stays independent. Copies share
/// a single binding and simultaneous use is rejected before entry.
class Prepared final {
public:
  RankPlan plan() const;
  Work work() const;
  native::Queue queue() const;
  Result run(const transport::Communicator& comm, native::Buffer input,
             transport::Call call = {}, const native::WaitList& after = {}) const;

private:
  struct State;
  friend class Engine;
  explicit Prepared(std::shared_ptr<State> state);
  State& checked() const;
  std::shared_ptr<State> state_;
};

/// A single Vortex2 device. Each device rank owns a process. The
/// collective kernel image and page pool must refer to the same device.
/// Pack, reduction, validation and publication use RV64 device code.
/// Only scheduled packets, mapping tables and lane reports cross the
/// host/device boundary on behalf of this engine.
class Engine final {
public:
  Engine(native::Module module, native::PagePool pool);

  /// Allocate private scratch and upload mappings once. The queue,
  /// module and pool stay live until all copies of the binding expire.
  Prepared prepare(native::Queue queue, RankPlan plan) const;

  /// Wait for explicit input dependencies, drive the rank to completion
  /// and return a private device result after the collective decision.
  /// Use one externally ordered queue. Keep input bytes stable until
  /// completion. Timeouts cannot preempt a running device command.
  Result run(native::Queue queue, const transport::Communicator& comm,
             const RankPlan& plan, native::Buffer input, transport::Call call = {},
             const native::WaitList& after = {}) const;

  /// Execute on a bridge's queue in the native ordering domain. The
  /// output is copied from private storage after the group decision,
  /// so input and output may alias. A failed final device copy can
  /// leave that output partially updated. Optional counters describe
  /// the collective itself, excluding the final device-to-device copy.
  b2::Command command(const native::Bridge& bridge, transport::Communicator comm,
                      RankPlan plan, native::Buffer input, native::Buffer output,
                      transport::Call call = {}, b2::Buffer counters = {}) const;

private:
  native::Kernel kernel_;
  native::PagePool pool_;
};

} // namespace aigpu::ccl::resident

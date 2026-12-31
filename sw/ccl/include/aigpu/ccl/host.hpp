// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/plan.hpp>

namespace aigpu::ccl {

class TensorPlan;

struct Input {
  const void* data;
  std::size_t bytes;
};

struct Output {
  void* data;
  std::size_t bytes;
};

struct Binding {
  Input input;
  Output output;
};

struct Result {
  Bytes bytes;
  std::size_t saturated = 0;
};

struct Statistics {
  std::size_t transfers = 0;
  std::size_t combined_elements = 0;
  std::size_t saturated_elements = 0;
  std::uint64_t payload_bytes = 0;
};

/// A rank-local execution state for custom transports. Send and receive
/// calls must follow local(rank).events exactly. Returned payloads live
/// until the next operation on the same participant. Each participant
/// belongs to one caller at a time.
class Participant final {
public:
  static Participant begin(const Plan& plan, Rank rank, Input input);
  static Participant begin(const TensorPlan& plan, Rank rank, Input input);
  Participant(Participant&&) noexcept;
  Participant& operator=(Participant&&) noexcept;
  ~Participant();
  Participant(const Participant&) = delete;
  Participant& operator=(const Participant&) = delete;

  Rank rank() const;
  bool ready() const;
  std::size_t remaining() const;
  std::size_t next() const;
  Input send(std::size_t event);
  void receive(std::size_t event, Input payload);
  Result finish();

private:
  struct State;
  explicit Participant(std::unique_ptr<State> state);
  State& checked() const;
  std::unique_ptr<State> state_;
};

/// Simultaneous execution over host buffers. All inputs are snapshotted
/// before any output is published. Separate rank outputs cannot overlap.
Statistics execute(const Plan& plan, const std::vector<Binding>& bindings);
std::vector<Result> execute(const Plan& plan, const std::vector<Bytes>& inputs);

} // namespace aigpu::ccl

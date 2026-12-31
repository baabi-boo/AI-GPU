// SPDX-License-Identifier: Apache-2.0
#pragma once

#include <aigpu/ccl/mlp.hpp>
#include <aigpu_dnn/ffn/model.hpp>
#include "../src/common.hpp"

namespace aigpu::ccl::mlp::detail {

using ccl::detail::add;
using ccl::detail::addressable;
using ccl::detail::check_rank;
using ccl::detail::invariant;
using ccl::detail::multiply;
using ccl::detail::require;
using kernels::Status;
namespace ffn = aigpu::dnn::ffn;

constexpr std::uint32_t single_owner = ffn::bit(AIGPU_FFN_DOWN_BIAS)
                                     | ffn::bit(AIGPU_FFN_RESIDUAL);

constexpr std::size_t source_slot(std::size_t operand) {
  return ffn::Schema::inputs + operand;
}

constexpr std::size_t destination_slot(std::size_t operand) {
  return operand == result ? ffn::Result : ffn::derivative(operand);
}

static_assert(source_slot(upstream) == ffn::Upstream);
static_assert(source_slot(hidden_keep) == ffn::HiddenMask);
static_assert(source_slot(output_keep) == ffn::ResultMask);
static_assert(source_slot(enabled) == ffn::Enabled);
static_assert(source_slot(source_count) == ffn::Model::slots);
static_assert(destination_count == ffn::Schema::inputs - ffn::Schema::outputs);

struct Partition {
  ffn::Plan plan;
  Share share;
  std::array<Field, source_count> sources;
  std::array<Field, destination_count> destinations;
};

struct ReductionPlan {
  std::vector<Segment> segments;
  std::size_t elements;
  std::size_t bytes;
  transport::Program program;
};

struct Schedule {
  Strategy strategy;
  ffn::Plan full;
  std::vector<Partition> partitions;
  std::size_t replicated;
  ReductionPlan reduction;

  const Partition& at(Rank rank) const;
};

struct Access {
  static const Schedule& schedule(const Model& model) {
    return model.checked();
  }
};

void check(Status status, const char* action);
Partition describe(const ffn::Model& global, ffn::Plan plan, Share share, bool owner);
ReductionPlan plan_reduction(const Topology& topology, const Partition& partition, Options options);
Input source(const Inputs& inputs, std::size_t operand);
Floats& destination(Outputs& outputs, std::size_t operand);
void validate(const ffn::Plan& plan, const Inputs& inputs);
Outputs evaluate(const ffn::Plan& plan, const Inputs& inputs, std::uint32_t workers);
Floats pack(const ReductionPlan& plan, Outputs& outputs);
void publish(const ReductionPlan& plan, const Result& reduced, Outputs& outputs);

enum class Backend : std::uint32_t {
  host = 1,
  resident = 2
};

/// One timeout for the sequence of protocol transactions in a layer.
/// Once constructed this object is responsible for abort on all errors
/// through reduction and local output validation.
class Protocol {
public:
  Protocol(const transport::Communicator& comm, transport::Call call);
  ~Protocol();

  Protocol(const Protocol&) = delete;
  Protocol& operator=(const Protocol&) = delete;

  const Partition& agree(const Schedule& schedule, const Inputs& inputs, Backend backend);
  transport::Call remaining() const;
  Report finish(transport::Report reduction, Statistics global);

private:
  using Clock = std::chrono::steady_clock;
  const transport::Communicator& comm_;
  transport::Call call_;
  Clock::time_point start_;
  Agreement agreement_;
  bool finished_ = false;

  void compare(Input bytes, const char* mismatch);
};

} // namespace aigpu::ccl::mlp::detail

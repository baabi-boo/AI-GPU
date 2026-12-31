// SPDX-License-Identifier: Apache-2.0
#include "launch.hpp"
#include "plan.hpp"
#include "runner.hpp"
#include "../../aigpu_blas/ports/execution.hpp"

namespace aigpu::dnn::objectives::native {
namespace {

using ports::Array;
using Frame = ports::Views<slot_count>;
using Bindings = ports::Bindings<slot_count>;
using Allocation = blas::wmma::detail::Allocation;

Bindings bind(const aigpu_ce_arrays& arrays, const Region& labels, const Region& summary) {
  Bindings bound{};
  bound.arrays[logits] = Array::read(arrays.logits);
  bound.arrays[mass] = Array::read(arrays.mass);
  bound.arrays[sample_weights] = Array::read(arrays.sample_weights);
  bound.arrays[class_weights] = Array::read(arrays.class_weights);
  bound.arrays[column_bias] = Array::read(arrays.column_bias);
  bound.arrays[score_bias] = Array::read(arrays.score_bias);
  bound.arrays[temperatures] = Array::read(arrays.temperatures);
  bound.arrays[upstream] = Array::read(arrays.upstream);
  bound.arrays[loss] = Array::write(arrays.loss);
  bound.arrays[probabilities] = Array::write(arrays.probabilities);
  bound.arrays[d_logits] = Array::write(arrays.d_logits);
  bound.arrays[d_mass] = Array::write(arrays.d_mass);
  bound.reads = {&labels, 1};
  bound.writes = {&summary, 1};
  return bound;
}

Status controls(const Plan& plan, const Bindings& bound) {
  const auto& layout = plan.layout();
  Status status = layout.check(bound.arrays, bound.reads, bound.writes);
  if (status != Status::ok) {
    return status;
  }
  for (auto slot : {sample_weights, class_weights, temperatures}) {
    for (size_t i = 0; i < layout.elements(slot); ++i) {
      float value = bound.arrays[slot].source[i];
      if (!kernels::finite(value)) {
        return Status::nonfinite;
      }
      if (value < 0 || (slot == temperatures && !value)) {
        return Status::invalid_argument;
      }
    }
  }
  return Status::ok;
}

/// Record buffers have different types and lifetimes from the floating
/// tensor arena. Keep their addresses private to a single invocation.
struct Side {
  Buffer labels;
  Buffer evidence;
  Buffer statistics;
};

template <typename Runner>
Outcome execute(const Plan& plan, const Frame& frame, const Side& side, Runner submit) {
  auto shape = plan.shape();
  Samples classifier;
  classifier.logits.input = frame.at(logits);
  classifier.logits.bias = frame.at(score_bias);
  classifier.logits.column_bias = frame.at(column_bias).data;
  classifier.logits.row_scales = frame.at(temperatures).data;
  classifier.logits.scale = shape.scale;
  classifier.logits.cap = shape.cap;
  classifier.targets.mass = frame.at(mass);
  classifier.targets.classes = side.labels;
  classifier.targets.sample_weights = frame.at(sample_weights).data;
  classifier.targets.class_weights = frame.at(class_weights).data;
  classifier.targets.ignore = shape.ignore;
  classifier.targets.smoothing = shape.smoothing;
  classifier.targets.z_loss = shape.z_loss;
  classifier.losses = plan.rows() ? frame.at(loss) : Tensor{};
  classifier.probabilities = frame.at(probabilities);
  classifier.evidence = side.evidence;
  Outcome outcome = submit(classifier);
  if (!outcome.success()) {
    return outcome;
  }
  auto scalar = plan.rows() ? Tensor{} : frame.at(loss);
  Finalize reduction{side.evidence, classifier.targets.class_weights, side.statistics,
                     scalar, shape.rows, shape.classes, plan.reduction()};
  outcome = submit(reduction);
  Adjoint source{frame.at(upstream), side.statistics, plan.reduction()};
  if (outcome.success() && plan.selected(AIGPU_CE_D_LOGITS)) {
    outcome = submit(LogitGradient{classifier.logits, classifier.targets, source, frame.at(d_logits)});
  }
  if (outcome.success() && plan.selected(AIGPU_CE_D_MASS)) {
    outcome = submit(MassGradient{classifier.logits, classifier.targets, source, frame.at(d_mass)});
  }
  return outcome;
}

void publish(const Statistics& record, aigpu_ce_summary* output) {
  if (output) {
    const auto& value = record.summary;
    *output = {value.active, value.ignored, value.correct, value.entropy.value(),
               value.regularization.value(), value.weights.value(),
               record.denominator, record.objective};
  }
}

class DeviceRecords {
public:
  Outcome prepare(const Engine& engine, const Plan& plan, const uint32_t* labels, Side& side) {
    auto context = engine.context();
    auto sizes = plan.sizes();
    if (sizes.label_bytes) {
      Outcome outcome = labels_.allocate(context, sizes.label_bytes);
      if (!outcome.success()) {
        return outcome;
      }
      outcome = labels_.write(context, 0, labels, sizes.label_bytes, Stage::upload);
      if (!outcome.success()) {
        return outcome;
      }
      side.labels = labels_.buffer();
    }
    Outcome outcome = storage_.allocate(context, sizes.record_bytes);
    if (!outcome.success()) {
      return outcome;
    }
    size_t offset = sizes.record_bytes - sizeof(Statistics);
    Buffer storage = storage_.buffer();
    Status status = storage.subrange(0, offset, side.evidence);
    if (status == Status::ok) {
      status = storage.subrange(offset, sizeof(Statistics), side.statistics);
    }
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::address};
  }

  Outcome read(const Engine& engine, const Plan& plan, Statistics& result) const {
    size_t offset = plan.sizes().record_bytes - sizeof(Statistics);
    Outcome outcome = storage_.read(engine.context(), offset, &result, sizeof(result),
                                     Stage::read_statistics);
    if (!outcome.success()) {
      return outcome;
    }
    const auto shape = plan.shape();
    Status status = result.check(shape.rows, shape.classes, plan.reduction());
    return status == Status::ok ? Outcome{} : Outcome{status, Stage::read_statistics};
  }

private:
  Allocation labels_;
  Allocation storage_;
};

Outcome prepare(const aigpu_ce_shape& shape, const aigpu_ce_arrays& arrays,
                Plan& plan, Region& labels, Region& summary, Bindings& bound) {
  Status status = Plan::build(shape, plan);
  if (status == Status::ok) {
    status = plan.side(arrays, labels, summary);
  }
  if (status == Status::ok) {
    bound = bind(arrays, labels, summary);
    status = controls(plan, bound);
  }
  return status == Status::ok ? Outcome{} : Outcome{status, Stage::validate};
}

} // namespace

Outcome requirements(const aigpu_ce_shape& shape, aigpu_ce_sizes& sizes) {
  Plan plan;
  Status status = Plan::build(shape, plan);
  if (status != Status::ok) {
    return {status, Stage::validate};
  }
  sizes = plan.sizes();
  return {};
}

Outcome host(const aigpu_ce_shape& shape, aigpu_ce_arrays arrays, uint32_t workers) {
  if (!workers) {
    return {Status::invalid_argument, Stage::validate};
  }
  Plan plan;
  Region labels;
  Region summary;
  Bindings bound;
  Outcome outcome = prepare(shape, arrays, plan, labels, summary, bound);
  if (!outcome.success()) {
    return outcome;
  }
  Statistics record;
  std::vector<LossRecord> evidence(shape.rows);
  Side side;
  side.labels = {labels.start, labels.bytes};
  side.evidence = {reinterpret_cast<uintptr_t>(evidence.data()), evidence.size() * sizeof(LossRecord)};
  side.statistics = {reinterpret_cast<uintptr_t>(&record), sizeof(record)};
  auto compute = [&](const Frame& frame) {
    auto submit = [&](const auto& operation) -> Outcome {
      Metrics metrics;
      Status status = tensor::run_host(operation, workers, metrics);
      return status == Status::ok ? Outcome{} : Outcome{status, invocation(operation).stage};
    };
    return execute(plan, frame, side, submit);
  };
  outcome = ports::host(plan.layout(), bound, compute);
  if (outcome.success()) {
    publish(record, arrays.summary);
  }
  return outcome;
}

Outcome run(Engine& engine, uint64_t budget, const aigpu_ce_shape& shape, aigpu_ce_arrays arrays) {
  Plan plan;
  Region labels;
  Region summary;
  Bindings bound;
  Outcome outcome = prepare(shape, arrays, plan, labels, summary, bound);
  if (!outcome.success()) {
    return outcome;
  }
  const auto sizes = plan.sizes();
  if (sizes.device_bytes > budget) {
    return {Status::insufficient_storage, Stage::allocate};
  }
  Statistics record;
  auto compute = [&](const Frame& frame) {
    DeviceRecords storage;
    Side side;
    auto active = storage.prepare(engine, plan, arrays.labels, side);
    if (!active.success()) {
      return active;
    }
    active = execute(plan, frame, side, [&](const auto& operation) { return engine.run(operation); });
    return active.success() ? storage.read(engine, plan, record) : active;
  };
  outcome = ports::run(engine, sizes.arena_bytes, plan.layout(), bound, compute);
  if (outcome.success()) {
    publish(record, arrays.summary);
  }
  return outcome;
}

} // namespace aigpu::dnn::objectives::native

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "workspace.hpp"
#include "gate_pullback.hpp"
#include "input_gradient.hpp"
#include "parameter_gradient.hpp"
#include "../gradient.hpp"
#include "../../aigpu_dnn/map.hpp"

namespace aigpu::moe::experts {

/// Optional leaves. A bias gradient requires its corresponding weight
/// gradient. Tying the residual includes its contribution in dInput
/// before conversion and requires an identical forward input view.
struct Gradients {
  Tensor input;
  Tensor residual;
  Tensor logits;
  Parameters parameters;
  bool tied = false;

  bool through_hidden() const {
    return !input.absent() || !parameters.gate.absent() || !parameters.up.absent();
  }

  bool through_down() const {
    return through_hidden() || !parameters.down.absent();
  }

  bool absent() const {
    return !through_down() && logits.absent() && residual.absent();
  }
};

/// The routing records are needed only to return logit gradients.
/// Sequence-local and global penalties use the same derivatives as a
/// standalone router pullback.
struct Router {
  Tape tape;
  Regularization regularization;
  Local local;

  bool overlaps(Region region) const {
    return tape.overlaps(region) || local.overlaps(region);
  }

  Status check(const Map& used, bool enabled) const {
    if (!enabled) {
      return regularization.balance || regularization.z || !local.absent()
               ? Status::invalid_argument : Status::ok;
    }
    Status status = tape.check();
    if (status != Status::ok) {
      return status;
    }
    const auto& a = tape.spec();
    const auto& b = used.spec;
    if (a.epoch != b.epoch || a.experts != b.experts || a.tokens != b.tokens
        || a.top != b.top || a.groups != b.groups || a.selected_groups != b.selected_groups
        || a.capacity != b.capacity || a.alignment != b.alignment || a.scale != b.scale
        || a.scoring != b.scoring || a.grouping != b.grouping || a.normalize != b.normalize
        || a.priority != b.priority || tape.map.summary.address != used.summary.address
        || tape.map.ranges.address != used.ranges.address || tape.map.rows.address != used.rows.address
        || tape.map.assignments.address != used.assignments.address) {
      return Status::wrong_order;
    }
    if (!local.absent()) {
      status = local.check(tape);
      if (status != Status::ok) {
        return status;
      }
    }
    return regularization.check();
  }
};

/// A training record fixes the dispatch and the saved activation inputs.
/// Backpropagation treats each quantization boundary as a straight-through
/// operation evaluated at the values in that record. The caller must keep
/// the forward parameters, activations and routing records immutable.
struct Backward {
  Forward forward;
  ReverseStorage storage;
  Tensor upstream;
  Gradients output;
  Router router;

  Scatter scatter() const {
    return {forward.network.map, {upstream, storage.down, {}, forward.result.alpha, 0,
                                  Weighting::route}};
  }

  WeightGradient coefficients() const {
    return {forward.network.map, forward.storage.packed, upstream,
            storage.coefficients, forward.result.alpha};
  }

  RouterGradient logits() const {
    return {router.tape, storage.coefficients, output.logits, router.regularization, router.local};
  }

  GatePullback pullback() const {
    const auto& network = forward.network;
    const auto& saved = forward.storage.hidden;
    return {network.map, network.geometry, network.parameters.down, storage.down,
            saved.gate, saved.up, storage.gate, storage.up};
  }

  InputGradient inputs() const {
    const auto& network = forward.network;
    return {network.map, network.geometry.widths, network.parameters.gate, network.parameters.up,
            storage.gate, storage.up, output.input, output.tied ? upstream : Tensor{},
            output.tied ? forward.result.beta : 0, network.source};
  }

  dnn::Pointwise residual() const {
    dnn::Epilogue scale;
    scale.alpha = forward.result.beta;
    return {upstream, output.residual, scale};
  }

  ParameterGradient gate_parameters() const {
    const auto& network = forward.network;
    return {network.map, network.input, storage.gate, output.parameters.gate, network.source};
  }

  ParameterGradient up_parameters() const {
    const auto& network = forward.network;
    return {network.map, network.input, storage.up, output.parameters.up, network.source};
  }

  ParameterGradient down_parameters() const {
    return {forward.network.map, forward.storage.hidden.product, storage.down,
            output.parameters.down, Source::packed};
  }

  Status check() const {
    Status status = forward.check();
    if (status != Status::ok) {
      return status;
    }
    if (output.absent() || !forward.storage.recorded()) {
      return Status::invalid_argument;
    }
    status = check_sources();
    if (status != Status::ok) {
      return status;
    }
    status = check_operations();
    if (status != Status::ok) {
      return status;
    }
    const auto& params = output.parameters;
    const Tensor* targets[] = {
      &storage.down, &storage.gate, &storage.up, &storage.coefficients,
      &output.input, &output.residual, &output.logits,
      &params.gate.matrix, &params.gate.bias, &params.up.matrix, &params.up.bias,
      &params.down.matrix, &params.down.bias
    };
    return disjoint(targets, ReadSet{*this});
  }

  template <typename Runner>
  Report run(Runner& runner) const {
    Report report;
    report.status = check();
    if (report.status != Status::ok) {
      return report;
    }
    if (!output.logits.absent()) {
      if (!report.launch(runner, Step::coefficients, coefficients())
          || !report.launch(runner, Step::logits, logits())) {
        return report;
      }
    }
    if (output.through_down() && !report.launch(runner, Step::scatter, scatter())) {
      return report;
    }
    if (output.through_hidden() && !report.launch(runner, Step::gate_pullback, pullback())) {
      return report;
    }
    if (!output.input.absent() && !report.launch(runner, Step::inputs, inputs())) {
      return report;
    }
    if (!output.residual.absent() && !report.launch(runner, Step::residual, residual())) {
      return report;
    }
    if (!output.parameters.gate.absent()
        && !report.launch(runner, Step::gate_parameters, gate_parameters())) {
      return report;
    }
    if (!output.parameters.up.absent()
        && !report.launch(runner, Step::up_parameters, up_parameters())) {
      return report;
    }
    if (!output.parameters.down.absent()
        && !report.launch(runner, Step::down_parameters, down_parameters())) {
      return report;
    }
    report.step = Step::complete;
    return report;
  }

private:
  struct ReadSet {
    const Backward& job;

    bool overlaps(Region region) const {
      return job.forward.overlaps(region) || job.upstream.overlaps(region)
          || (!job.output.logits.absent() && job.router.overlaps(region));
    }
  };

  bool tied_views() const {
    const auto& a = forward.network.input;
    const auto& b = forward.result.residual;
    return forward.network.source == Source::tokens && a.rows == b.rows && a.cols == b.cols
        && a.data.address == b.data.address && a.scales.address == b.scales.address
        && a.pitch == b.pitch && a.scale_pitch == b.scale_pitch
        && a.layout == b.layout && a.format == b.format
        && a.scaling == b.scaling && a.tensor_scale == b.tensor_scale;
  }

  Status check_sources() const {
    const auto& network = forward.network;
    if (output.tied && (output.input.absent() || !output.residual.absent() || !tied_views())) {
      return Status::invalid_argument;
    }
    if (!output.residual.absent() && forward.result.residual.absent()) {
      return Status::invalid_argument;
    }
    const auto& leaves = output.parameters;
    const auto& weights = network.parameters;
    if ((!leaves.gate.bias.absent() && weights.gate.bias.absent())
        || (!leaves.up.bias.absent() && weights.up.bias.absent())
        || (!leaves.down.bias.absent() && weights.down.bias.absent())) {
      return Status::invalid_argument;
    }
    Status status = router.check(network.map, !output.logits.absent());
    if (status != Status::ok) {
      return status;
    }
    if (!output.logits.absent()) {
      const auto& hidden = forward.storage.hidden;
      const Tensor* saved[] = {&hidden.product, &hidden.gate, &hidden.up, &forward.storage.packed,
                               &forward.result.output};
      status = disjoint(saved, router);
      if (status != Status::ok) {
        return status;
      }
    }
    return dnn::require_shape(upstream, network.map.spec.tokens, network.geometry.widths.output);
  }

  Status check_operations() const {
    // Check all scratch even for partial derivative requests so an
    // inactive slot cannot accidentally alias a requested output.
    Status status = scatter().check();
    if (status == Status::ok) {
      status = pullback().check();
    }
    if (status == Status::ok) {
      status = coefficients().check();
    }
    if (status != Status::ok) {
      return status;
    }
    const Tensor* scratch[] = {&storage.down, &storage.gate, &storage.up, &storage.coefficients};
    for (const auto* slot : scratch) {
      if (slot->format != quant::Format::f32 || slot->tensor_scale != 1) {
        return Status::invalid_argument;
      }
    }
    if (!output.input.absent()) {
      status = inputs().check();
    }
    if (status == Status::ok && !output.residual.absent()) {
      status = residual().check();
    }
    if (status == Status::ok && !output.logits.absent()) {
      status = logits().check();
    }
    if (status == Status::ok && !output.parameters.gate.absent()) {
      status = gate_parameters().check();
    }
    if (status == Status::ok && !output.parameters.up.absent()) {
      status = up_parameters().check();
    }
    if (status == Status::ok && !output.parameters.down.absent()) {
      status = down_parameters().check();
    }
    return status;
  }
};

} // namespace aigpu::moe::experts

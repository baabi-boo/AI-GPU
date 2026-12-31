// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "down.hpp"
#include "expand.hpp"
#include "../transfer.hpp"

namespace aigpu::moe::experts {

struct Network {
  Map map;
  Geometry geometry;
  Parameters parameters;
  Tensor input;
  Source source = Source::tokens;

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    status = geometry.check(map.spec);
    if (status != Status::ok) {
      return status;
    }
    if (source != Source::tokens && source != Source::packed) {
      return Status::unsupported;
    }
    auto widths = geometry.widths;
    status = parameters.check(map.spec, widths);
    if (status != Status::ok) {
      return status;
    }
    size_t rows = source == Source::tokens ? map.spec.tokens : map.spec.rows();
    return dnn::require_shape(input, rows, widths.input);
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || parameters.overlaps(region) || input.overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }
};

struct Result {
  Tensor output;
  Tensor residual;
  float alpha = 1;
  float beta = 0;

  bool overlaps(Region region) const {
    return output.overlaps(region) || residual.overlaps(region);
  }
};

struct Activations {
  Hidden hidden;
  Tensor packed;

  bool recorded() const {
    return !packed.absent() && hidden.recorded();
  }

  bool overlaps(Region region) const {
    return hidden.overlaps(region) || packed.overlaps(region);
  }
};

enum class Step : uint8_t {
  validate,
  expand,
  project,
  combine,
  scatter,
  coefficients,
  logits,
  gate_pullback,
  inputs,
  gate_parameters,
  up_parameters,
  down_parameters,
  residual,
  complete
};

struct Report {
  Status status = Status::ok;
  Step step = Step::validate;
  size_t launches = 0;
  Metrics metrics;

  bool success() const {
    return status == Status::ok && step == Step::complete;
  }

  template <typename Runner, typename Operation>
  bool launch(Runner& runner, Step phase, const Operation& operation) {
    step = phase;
    ++launches;
    Metrics next;
    status = runner.run(operation, next);
    if (status == Status::ok) {
      status = metrics.add(next);
    }
    return status == Status::ok;
  }
};

/// All writable buffers remain disjoint across launches, including
/// buffers no longer read once a later stage begins. This preserves
/// reusable input tensors and leaves a complete record for training.
template <size_t Count, typename ReadOnly>
Status disjoint(const Tensor* const (&outputs)[Count], const ReadOnly& source) {
  for (size_t i = 0; i < Count; ++i) {
    const Tensor& target = *outputs[i];
    if (target.absent()) {
      continue;
    }
    if (source.overlaps(target.data.region()) || source.overlaps(target.scales.region())) {
      return Status::overlap;
    }
    for (size_t j = 0; j < i; ++j) {
      if (target.overlaps(*outputs[j])) {
        return Status::overlap;
      }
    }
  }
  return Status::ok;
}

/// Passing an empty packed output folds the down projection directly
/// into the weighted token reduction. Otherwise the packed encoding is
/// a real conversion boundary and can affect the combined result.
struct Forward {
  Network network;
  Result result;
  Activations storage;

  bool fused() const {
    return storage.packed.absent();
  }

  bool overlaps(Region region) const {
    return network.overlaps(region) || result.overlaps(region) || storage.overlaps(region);
  }

  Expand expand() const {
    const auto& weights = network.parameters;
    return {network.map, network.geometry, network.input, weights.gate, weights.up,
            storage.hidden, network.source};
  }

  Down project() const {
    const auto& map = network.map;
    auto widths = network.geometry.widths;
    const auto& weight = network.parameters.down;
    if (fused()) {
      return {map, widths, storage.hidden.product, weight, result.output,
              result.residual, result.alpha, result.beta, Destination::combined};
    }
    return {map, widths, storage.hidden.product, weight, storage.packed,
            {}, 1, 0, Destination::packed};
  }

  Combine combine() const {
    return {network.map, {storage.packed, result.output, result.residual, result.alpha, result.beta,
                          Weighting::route}};
  }

  Status check() const {
    Status status = network.check();
    if (status != Status::ok) {
      return status;
    }
    status = expand().check();
    if (status != Status::ok) {
      return status;
    }
    status = project().check();
    if (status != Status::ok) {
      return status;
    }
    if (!fused()) {
      status = combine().check();
      if (status != Status::ok) {
        return status;
      }
    }
    const auto& hidden = storage.hidden;
    const Tensor* outputs[] = {&result.output, &hidden.product, &hidden.gate, &hidden.up, &storage.packed};
    status = disjoint(outputs, network);
    if (status != Status::ok) {
      return status;
    }
    if (hidden.overlaps(result.residual) || storage.packed.overlaps(result.residual)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  template <typename Runner>
  Report run(Runner& runner) const {
    Report report;
    report.status = check();
    if (report.status != Status::ok) {
      return report;
    }
    if (report.launch(runner, Step::expand, expand())
        && report.launch(runner, Step::project, project())
        && (fused() || report.launch(runner, Step::combine, combine()))) {
      report.step = Step::complete;
    }
    return report;
  }
};

} // namespace aigpu::moe::experts

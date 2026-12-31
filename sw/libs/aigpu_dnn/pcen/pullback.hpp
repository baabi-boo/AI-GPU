// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::dnn::pcen::detail {

/// One local vector-Jacobian product. Retain the incoming cotangent
/// separately for the self-reference branch. Its sensitivity belongs
/// to later frames and cannot be folded into the local cancellation.
struct Pullback {
  Total future;
  Total memory;
  Total previous;
  Total direct;
  Total reference;
  Total smoothing;
  Total strength;
  Total bias;
  Total exponent;
  Total epsilon;

  Status evaluate(const Parameters& p, double energy, double source, Total prior,
                  double dy, Total suffix, bool self, bool prime) {
    double a = prime ? 1 : p.smoothing;
    Total state = transition(prior, source, a);
    Response local;
    auto status = local.evaluate(energy, state, p);
    if (status != Status::ok || !suffix.valid()) {
      return status == Status::ok ? Status::malformed : status;
    }
    future = suffix;
    multiply(epsilon, dy, local.memory);
    memory = future;
    memory.merge(epsilon);
    previous = weighted(memory, 1-a);
    if (!prime) {
      auto difference = add(prior, -source);
      smoothing = weighted(memory, -difference.high);
      smoothing.merge(weighted(memory, -difference.low));
    }
    multiply(strength, dy, local.strength);
    multiply(bias, dy, local.bias);
    multiply(exponent, dy, local.exponent);
    if (self) {
      multiply(direct, dy, local.self(energy, prior, a, p));
      direct.merge(weighted(future, a));
    } else {
      multiply(direct, dy, local.direct);
      reference = weighted(memory, a);
    }
    return previous.valid() ? Status::ok : Status::overflow;
  }

  void accumulate(const Record& item, size_t c) const {
    size_t part = 0;
    auto update = [&](uint32_t bit, Total term) {
      if (item.model.wants(bit)) {
        item.row(ParameterSums, part++).merge(c, term);
      }
    };
    update(AIGPU_PCEN_SMOOTHING, smoothing);
    update(AIGPU_PCEN_STRENGTH, strength);
    update(AIGPU_PCEN_BIAS, bias);
    update(AIGPU_PCEN_EXPONENT, exponent);
    update(AIGPU_PCEN_EPSILON, epsilon);
  }
};

/// Reverse a complete channel row. The adjoint to each selected
/// channel is private to its example, including when multiple
/// receptive fields choose the same maximum.
inline Status transpose(const Record& item, size_t t, Row previous, Metrics& metrics) {
  bool restart;
  auto status = item.restart(t, restart);
  if (status != Status::ok) {
    return status;
  }
  const auto& model = item.model;
  const auto& cfg = item.cfg;
  const auto& data = item.data;
  const float* source = item.references(t);
  bool prime = restart && model.has(AIGPU_PCEN_PRIME);
  bool separate = model.has(AIGPU_PCEN_REFERENCE);
  bool input = model.wants(AIGPU_PCEN_INPUT);
  bool scatter = separate ? model.wants(AIGPU_PCEN_REF) : input;
  Selection selected(source, cfg.channels, cfg.radius, item.slab(Candidates));
  auto sums = item.row(RowSums);
  auto suffix = item.row(Suffix);
  if (scatter) {
    sums.clear();
  }
  for (size_t c = 0; c < cfg.channels; ++c) {
    size_t winner = selected.next();
    size_t i = item.signal(t, c);
    Total prior = restart ? item.initial(c) : previous.get(c);
    if (!prior.valid() || prior.value() < 0) {
      return Status::malformed;
    }
    Parameters p;
    status = Parameters::read(data, c, p);
    Pullback partial;
    if (status == Status::ok) {
      status = partial.evaluate(p, data.source(Input)[i], source[winner], prior,
                                data.source(Upstream)[i], suffix.get(c),
                                !separate && winner == c, prime);
    }
    if (status != Status::ok) {
      return status;
    }
    partial.accumulate(item, c);
    if (restart && model.wants(AIGPU_PCEN_STATE)) {
      item.row(InitialSums).merge(c, partial.previous);
    }
    suffix.set(c, restart ? Total{} : partial.previous);
    if (scatter) {
      sums.merge(winner, partial.reference);
    }
    if (input) {
      if (separate) {
        status = data.write(DInput, i, partial.direct.value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      } else {
        sums.merge(c, partial.direct);
      }
    }
  }
  if (scatter) {
    size_t target = separate ? DReference : DInput;
    for (size_t c = 0; c < cfg.channels; ++c) {
      status = data.write(target, item.signal(t, c), sums.get(c).value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
  }
  return Status::ok;
}

} // namespace aigpu::dnn::pcen::detail

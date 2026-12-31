// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::soft_dtw::detail {

using contrast::detail::difference;
using contrast::detail::product;
using contrast::detail::scaled;

struct Cost {
  Total value{};
  bool reached = false;

  void store(double* destination) const {
    destination[0] = value.high;
    destination[1] = value.low;
    destination[2] = reached;
  }

  static Status load(const double* source, Cost& result) {
    Total sum{source[0], source[1]};
    if (!sum.valid() || !(source[2] == 0 || source[2] == 1)
        || (!source[2] && (sum.high || sum.low))) {
      return Status::malformed;
    }
    result = {sum, source[2] == 1};
    return Status::ok;
  }

  Cost penalized(double penalty) const {
    Cost next = *this;
    if (reached) {
      next.value.add(penalty);
    }
    return next;
  }
};

/// Conditional probabilities over predecessors, given a path through
/// this cell. The partial with respect to gamma is the negative entropy
/// of this local choice. Both are independent of the local cell cost.
struct Transition {
  double probability[3]{};
  double entropy = 0;

  /// Recover the complement of a dominant branch from the other
  /// probabilities. At tiny gamma its rounded value can be exactly
  /// one even when a discarded tail matters to the transpose.
  Total mass(size_t branch) const {
    if (probability[branch] <= .5) {
      return {probability[branch], 0};
    }
    Total value{1, 0};
    for (size_t j = 0; j < 3; ++j) {
      if (j != branch) {
        value.add(-probability[j]);
      }
    }
    return value;
  }

  void store(double* destination) const {
    for (size_t i = 0; i < 3; ++i) {
      destination[i] = probability[i];
    }
    destination[3] = entropy;
  }

  static Status load(const double* source, Transition& result) {
    Transition out;
    double total = 0;
    for (size_t i = 0; i < 3; ++i) {
      if (!(source[i] >= 0 && source[i] <= 1)) {
        return Status::malformed;
      }
      out.probability[i] = source[i];
      total += source[i];
    }
    if (!(source[3] >= 0 && source[3] < 1.1)
        || __builtin_fabs(total - 1) > 1e-12) {
      return Status::malformed;
    }
    out.entropy = source[3];
    result = out;
    return Status::ok;
  }
};

/// The minimum is an explicit term of one in the shifted partition.
/// All other terms enter log1p as a separate tail. Unreachable cells
/// are represented by a bit rather than infinity, avoiding inf-inf.
inline Status combine(const Cost (&choices)[3], double gamma,
                      Cost& result, Transition& edge) {
  size_t best = 3;
  for (size_t k = 0; k < 3; ++k) {
    if (choices[k].reached && (best == 3 ||
        difference(choices[k].value, choices[best].value).value() < 0)) {
      best = k;
    }
  }
  result = {};
  edge = {};
  if (best == 3) {
    return Status::ok;
  }
  result = choices[best];
  edge.probability[best] = 1;
  if (!gamma) {
    return Status::ok;
  }
  Total tail;
  Total expectation;
  for (size_t k = 0; k < 3; ++k) {
    if (k == best || !choices[k].reached) {
      continue;
    }
    double offset = difference(choices[k].value, result.value).value()/gamma;
    if (!(offset >= 0) || !__builtin_isfinite(offset)) {
      return Status::overflow;
    }
    double term = exp(-offset);
    tail.add(term);
    ffn::multiply(expectation, term, offset);
    edge.probability[k] = term;
  }
  double logarithm = log1p(tail.value());
  double mass = 1+tail.value();
  for (double& q : edge.probability) {
    q /= mass;
  }
  edge.entropy = logarithm + expectation.value()/mass;
  ffn::multiply(result.value, -gamma, logarithm);
  return result.value.valid() ? Status::ok : Status::overflow;
}

} // namespace aigpu::dnn::soft_dtw::detail

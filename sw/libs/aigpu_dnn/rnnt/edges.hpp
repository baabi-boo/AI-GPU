// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "cell.hpp"

namespace aigpu::dnn::rnnt::detail {

/// The reverse mass at a cell is a sum over its blank and optional
/// target edge. Factoring out the probability of visiting the cell
/// turns its local pullback into a conditional class derivative.
struct Edges {
  Path blank_tail;
  Path label_tail;
  Path future;
  double visit = 0;
  double p_blank = 0;
  double p_label = 0;

  Status evaluate(const Cell& cell, Path blank, Path label, Path alpha, Path likelihood) {
    blank_tail = blank;
    label_tail = cell.label == UINT32_MAX ? Path{} : label.extend({-cell.penalty, 0});
    Path a = blank_tail.extend(cell.blank_log);
    Path b = label_tail.extend(cell.label_log);
    future = a;
    future.join(b);
    visit = p_blank = p_label = 0;
    if (!future.valid() || !alpha.valid() || !likelihood.valid() || !likelihood.reachable()) {
      return Status::malformed;
    }
    if (!future.reachable() || !alpha.reachable()) {
      return Status::ok;
    }
    auto mass = alpha.combine(future);
    visit = exp(ctc::difference(mass.log, likelihood.log).value());
    p_blank = a.reachable() ? visit * exp(ctc::difference(a.log, future.log).value()) : 0;
    p_label = b.reachable() ? visit * exp(ctc::difference(b.log, future.log).value()) : 0;
    return __builtin_isfinite(visit) && __builtin_isfinite(p_blank) && __builtin_isfinite(p_label)
         ? Status::ok : Status::overflow;
  }

  Status gradient(const Config& c, const Cell& cell, size_t column, double& result) const {
    if (!visit) {
      result = 0;
      return Status::ok;
    }
    Path suffix;
    if (column == c.blank) {
      suffix = blank_tail;
    } else if (column == cell.label) {
      suffix = label_tail;
    }
    ctc::detail::Occupancy conditional;
    auto local = cell.score(column);
    Status status = ctc::detail::Occupancy::evaluate(c.kind, local, suffix, future, conditional);
    if (status == Status::ok) {
      result = visit * conditional.gradient;
    }
    return status;
  }
};

} // namespace aigpu::dnn::rnnt::detail

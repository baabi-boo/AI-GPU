// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "joint.hpp"

namespace aigpu::dnn::rnnt::detail {

/// At most two vocabulary entries can advance a valid path. A late
/// target multiplies its transition mass by exp(-penalty). The lost
/// probability joins all other causes of rejection at this cell.
class Cell {
public:
  Cell(const Example& item, size_t time, size_t position)
      : label(item.permits(time, position) ? item.target.labels[position] : UINT32_MAX),
        penalty(item.penalty(time)),
        item_(item), time_(time), position_(position),
        joint_(item.model.joint() ? item.partials(Logits) : Sums{}),
        raw_{nullptr, item.data.source(Bias).data, item.config.classes, item.config.kind,
             item.config.scale, item.config.cap} {
    if (!item.model.joint()) {
      raw_.scores = item.data.source(Scores).data + item.cell(time, position) * raw_.classes;
    }
  }

  Cell(const Example&&, size_t, size_t) = delete;

  Status evaluate(bool derivatives) {
    norm = {};
    excluded = 0;
    if (item_.model.joint()) {
      Status status = Joint(item_).project(time_, position_, derivatives && item_.model.features());
      if (status != Status::ok) {
        return status;
      }
    } else {
      Status status = raw_.check();
      if (status != Status::ok) {
        return status;
      }
    }
    if (item_.model.normalized()) {
      normalize();
    }
    blank_log = score(item_.config.blank);
    if (label != UINT32_MAX) {
      label_log = score(label);
    }
    return blank_log.valid() && label_log.valid() && __builtin_isfinite(excluded)
         ? Status::ok : Status::overflow;
  }

  Total score(size_t symbol) const {
    Total result = raw_.centered(affine(symbol), norm.peak);
    result.add(-norm.log_mass);
    return result;
  }

  double slope(size_t symbol) const {
    if (raw_.cap == 0) {
      return 1;
    }
    auto pair = ffn::Logistic::evaluate(2 * affine(symbol).value() / raw_.cap);
    return 4 * pair.high * pair.low;
  }

  /// Relative to the peak, the cap slope changes by
  /// (tanh(peak) - tanh(z)) * (tanh(peak) + tanh(z)). Form both
  /// factors as differences so either near-equal or opposite scores
  /// retain the low term of a compensated joint projection.
  double slope_change(size_t symbol) const {
    if (!raw_.cap || symbol == norm.column) {
      return 0;
    }
    Total z = affine(symbol);
    Total p = norm.peak;
    double difference = raw_.centered(p, z).value() / raw_.cap;
    double sum = raw_.centered(p, {-z.high, -z.low}).value() / raw_.cap;
    return difference * sum;
  }

  Path emission(Path prefix) const {
    if (label == UINT32_MAX) {
      return {};
    }
    return prefix.extend(label_log).extend({-penalty, 0});
  }

  uint32_t label;
  double penalty;
  Total blank_log;
  Total label_log;
  ctc::Normalizer norm;
  double excluded = 0;

private:
  const Example& item_;
  size_t time_;
  size_t position_;
  Sums joint_;
  ctc::Emission raw_;

  Total affine(size_t symbol) const {
    return joint_.data ? joint_.get(symbol) : raw_.affine(symbol);
  }

  void normalize() {
    const auto& target = item_.target;
    norm.peak = affine(0);
    for (size_t i = 1; i < raw_.classes; ++i) {
      Total z = affine(i);
      if (ctc::difference(z, norm.peak).value() > 0) {
        norm.peak = z;
        norm.column = static_cast<uint32_t>(i);
      }
    }
    bool blank_allowed = time_ + 1 < target.frames || position_ == target.length;
    Total others;
    Total rejected;
    for (size_t i = 0; i < raw_.classes; ++i) {
      double mass = 1;
      if (i != norm.column) {
        mass = exp(raw_.centered(affine(i), norm.peak).value());
        others.add(mass);
      }
      if (i == label) {
        ffn::multiply(rejected, mass, -expm1(-penalty));
      } else if (i != target.blank || !blank_allowed) {
        rejected.add(mass);
      }
    }
    norm.log_mass = log1p(others.value());
    excluded = rejected.value() / (1 + others.value());
  }
};

} // namespace aigpu::dnn::rnnt::detail

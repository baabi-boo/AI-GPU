// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "taper.hpp"

namespace aigpu::dnn::resample {

namespace detail {

inline Status shift(const Data& data, size_t batch, double& value) {
  if (batch >= data.model.config.batches) {
    return Status::invalid_argument;
  }
  auto delays = data.source(Delays);
  double delay = delays.data ? delays[batch] : 0;
  if (!(delay >= -.5 && delay <= .5)) {
    return Status::invalid_argument;
  }
  value = delay;
  return Status::ok;
}

/// Parameter order is shared by the compact phase tables and the
/// reduction plane. Only requested derivatives consume either space.
class Parameters {
public:
  explicit Parameters(const Model& model) {
    if (model.has(AIGPU_RESAMPLE_D_DELAYS)) {
      slots_[count_++] = DDelays;
    }
    if (model.has(AIGPU_RESAMPLE_D_ROLLOFF)) {
      slots_[count_++] = DRolloff;
    }
    if (model.has(AIGPU_RESAMPLE_D_BETA)) {
      slots_[count_++] = DBeta;
    }
  }

  size_t count() const {
    return count_;
  }

  size_t slot(size_t index) const {
    return index < count_ ? slots_[index] : SlotCount;
  }

  double& select(Tap& tap, size_t index) const {
    if (slot(index) == DDelays) {
      return tap.delay;
    }
    if (slot(index) == DRolloff) {
      return tap.rolloff;
    }
    return tap.beta;
  }

private:
  size_t count_ = 0;
  size_t slots_[3]{};
};

class Bank {
public:
  explicit Bank(const Data& data)
      : shape(data.model.grid()), parameters(data.model), data_(data),
        config_(data.model.config), taper_(config_),
        table_(data.temporary(Coefficients).data) {}

  Bank(const Data&&) = delete;

  Status prepare(size_t batch, size_t phase) const {
    if (!table_ || batch >= data_.model.tables() || phase >= shape.phases) {
      return Status::invalid_argument;
    }
    double delay;
    Status status = shift(data_, batch, delay);
    if (status != Status::ok) {
      return status;
    }
    auto center = shape.center(phase);
    double* coefficients = block(batch, phase);
    for (size_t i = 0; i < shape.taps; ++i) {
      Tap tap = generate(center, i, delay);
      *coefficients++ = tap.value;
      for (size_t p = 0; p < parameters.count(); ++p) {
        *coefficients++ = parameters.select(tap, p);
      }
    }
    return Status::ok;
  }

  /// Adjacent frames share no writable state. The crop determines
  /// which phase occurs first. After up outputs, the same tap vector
  /// repeats at a source location shifted by down whole samples.
  const double* coefficients(size_t batch, size_t output) const {
    if (!table_) {
      return nullptr;
    }
    size_t bank = data_.model.has(AIGPU_RESAMPLE_DELAYS) ? batch : 0;
    return block(bank, output % shape.up);
  }

  Tap tap(const double* phase, Grid::Center center, size_t index, double delay) const {
    if (!phase) {
      return generate(center, index, delay);
    }
    const double* row = phase + index * (1+parameters.count());
    Tap value{row[0]};
    for (size_t p = 0; p < parameters.count(); ++p) {
      parameters.select(value, p) = row[p+1];
    }
    return value;
  }

  const Grid shape;
  const Parameters parameters;

private:
  const Data& data_;
  const Config& config_;
  Taper taper_;
  double* table_;

  double* block(size_t batch, size_t phase) const {
    size_t row = (batch*shape.phases + phase) * shape.taps;
    return table_ + row * (1+parameters.count());
  }

  Tap generate(Grid::Center center, size_t index, double delay) const {
    return Tap::evaluate(config_, shape, taper_, center.remainder, index, delay);
  }
};

struct Prepare {
  static bool required(const Model& model) {
    return model.tables() != 0;
  }

  static size_t tasks(const Model& model) {
    return model.tables() * model.grid().phases;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Bank bank(data);
    size_t phases = bank.shape.phases;
    for (size_t item = range.begin; item < range.end; ++item) {
      Status status = bank.prepare(item / phases, item % phases);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Prepare>;

} // namespace aigpu::dnn::resample

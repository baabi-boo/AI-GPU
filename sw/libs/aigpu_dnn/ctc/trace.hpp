// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "row.hpp"

namespace aigpu::dnn::ctc::detail {

/// A trace partitions all persistent state by sequence. The only
/// shared work across sequences is the final weighted reduction.
class Trace {
public:
  Trace(const Data& data, size_t batch)
      : data_(data), batch_(batch) {}

  Trace(const Data&&, size_t) = delete;

  Status open() {
    Status status = Target::load(data_, batch_, target);
    if (status == Status::ok && weight() < 0) {
      return Status::invalid_argument;
    }
    return status;
  }

  double weight() const {
    auto weights = data_.source(Weights);
    return weights.data ? weights[batch_] : 1;
  }

  double factor() const {
    const auto& c = data_.model.config;
    switch (c.reduction) {
    case AIGPU_CTC_MEAN:
      return 1 / (double(c.batches) * kernels::maximum<size_t>(1, target.length));
    case AIGPU_CTC_BATCH_MEAN:
      return 1 / double(c.batches);
    default:
      return 1;
    }
  }

  double upstream() const {
    auto dy = data_.source(Upstream);
    if (!dy.data) {
      return 0;
    }
    size_t row = data_.model.config.reduction == AIGPU_CTC_ROWS ? batch_ : 0;
    return double(dy[row]) * factor();
  }

  size_t row(size_t time) const {
    return batch_ * data_.model.config.tokens + time;
  }

  size_t index(size_t time, size_t column) const {
    return row(time) * data_.model.config.classes + column;
  }

  Emission emission(size_t time) const {
    return Emission::at(data_, row(time));
  }

  void save(size_t time, const Normalizer& value) const {
    auto records = data_.temporary(Normalizers);
    if (records.data) {
      value.store(records.data + 4 * row(time));
    }
  }

  Status recover(size_t time, Normalizer& result) const {
    auto records = data_.temporary(Normalizers);
    if (!records.data) {
      result = {};
      return Status::ok;
    }
    size_t classes = data_.model.config.classes;
    return Normalizer::load(records.data + 4 * row(time), classes, result);
  }

  Paths rolling(size_t local) const {
    size_t offset = batch_ * data_.model.rolling() + local;
    return states(Alpha, offset);
  }

  Paths checkpoint(size_t chunk) const {
    size_t offset = batch_ * data_.model.checkpoints() + chunk;
    return states(Checkpoints, offset);
  }

  Paths suffix(size_t parity) const {
    return states(Beta, 2 * batch_ + parity);
  }

  Paths branches() const {
    size_t classes = data_.model.config.classes;
    return {data_.temporary(Branch).data + 2 * batch_ * classes, classes};
  }

  Paths bias() const {
    size_t classes = data_.model.config.classes;
    return {data_.temporary(BiasPartials).data + 2 * batch_ * classes, classes};
  }

  void record(const Path& result) const {
    result.store(data_.temporary(Likelihood).data + 2 * batch_);
  }

  Status read(Path& result) const {
    Path path = Path::load(data_.temporary(Likelihood).data + 2 * batch_);
    if (!path.valid() || (!path.reachable() && !data_.model.has(AIGPU_CTC_ZERO_INFINITY))) {
      return Status::malformed;
    }
    result = path;
    return Status::ok;
  }

  Target target;

private:
  const Data& data_;
  size_t batch_;

  Paths states(size_t slot, size_t offset) const {
    size_t start = offset * data_.model.states() * 2;
    return {data_.temporary(slot).data + start, target.states()};
  }
};

inline void advance(const Target& target, const Paths& previous, const Paths& next,
                    size_t time, const Emission& row, const Normalizer& normalizer) {
  for (size_t state = 0; state < target.states(); ++state) {
    Path path;
    if (target.allowed(state, time)) {
      auto incoming = target.incoming(previous, state);
      if (incoming.reachable()) {
        path = incoming.extend(normalizer.log_probability(row, target.label(state)));
      }
    }
    next.set(state, path);
  }
}

} // namespace aigpu::dnn::ctc::detail

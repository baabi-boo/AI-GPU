// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::rnnt::detail {

/// Scratch tables store each compensated sum as two binary64 words.
struct Sums {
  double* data = nullptr;
  size_t count = 0;

  void clear() const {
    for (size_t i = 0; i < count * 2; ++i) {
      data[i] = 0;
    }
  }

  Total get(size_t i) const {
    return {data[2*i], data[2*i+1]};
  }

  void set(size_t i, Total sum) const {
    data[2*i] = sum.high;
    data[2*i+1] = sum.low;
  }

  void multiply(size_t i, double a, double b) const {
    Total sum = get(i);
    ffn::multiply(sum, a, b);
    set(i, sum);
  }
};

class Example {
public:
  Example(const Data& frame, size_t batch)
      : data(frame), model(frame.model), config(frame.model.config), index(batch) {}

  Example(const Data&&, size_t) = delete;

  Status open() {
    if (index >= config.batches) {
      return Status::invalid_argument;
    }
    target.frames = indices(InputLengths)[index];
    target.length = indices(TargetLengths)[index];
    target.blank = config.blank;
    if (target.frames > config.tokens || target.length > config.targets) {
      return Status::malformed;
    }
    if (target.length) {
      size_t start = index * config.targets;
      target.labels = indices(Targets) + start;
      if (model.has(AIGPU_RNNT_WINDOWS)) {
        target.first = indices(First) + start;
        target.stop = indices(Stop) + start;
      }
    }
    if (weight() < 0) {
      return Status::invalid_argument;
    }
    return target.check(config.classes);
  }

  size_t row(size_t time) const {
    return index * config.tokens + time;
  }

  size_t prediction(size_t position) const {
    return index * model.columns() + position;
  }

  size_t cell(size_t time, size_t position) const {
    return row(time) * model.columns() + position;
  }

  double weight() const {
    return model.has(AIGPU_RNNT_WEIGHTS) ? data.source(Weights)[index] : 1;
  }

  double divisor() const {
    if (config.reduction == AIGPU_CTC_BATCH_MEAN) {
      return config.batches;
    }
    if (config.reduction == AIGPU_CTC_MEAN) {
      return double(config.batches) * kernels::maximum<size_t>(1, target.length);
    }
    return 1;
  }

  double upstream() const {
    if (!config.gradients) {
      return 0;
    }
    size_t at = config.reduction == AIGPU_CTC_ROWS ? index : 0;
    return data.source(Upstream)[at] / divisor();
  }

  double penalty(size_t time) const {
    double denominator = target.frames > 1 ? target.frames - 1 : 1;
    return double(config.delay) * time / denominator;
  }

  bool permits(size_t time, size_t position) const {
    return position < target.length
        && (!target.first || (time >= target.first[position] && time < target.stop[position]));
  }

  double* slab(size_t slot) const {
    auto values = data.temporary(slot);
    return values.data ? values.data + index * (values.size / config.batches) : nullptr;
  }

  Sums partials(size_t slot) const {
    return {slab(slot), data.planes[slot].bytes / sizeof(double) / config.batches / 2};
  }

  Paths alpha(size_t local) const {
    return slice(Alpha, local);
  }

  Paths beta(size_t parity) const {
    return slice(Beta, parity);
  }

  Paths checkpoint(size_t chunk) const {
    return slice(Checkpoints, chunk);
  }

  Status record(Path likelihood) const {
    if (!likelihood.valid()) {
      return Status::overflow;
    }
    if (!likelihood.reachable() && !model.has(AIGPU_RNNT_ZERO_INFINITY)) {
      return Status::rejected;
    }
    likelihood.store(slab(Likelihood));
    return Status::ok;
  }

  Status read(Path& result) const {
    auto path = Path::load(slab(Likelihood));
    if (!path.valid() || (!path.reachable() && !model.has(AIGPU_RNNT_ZERO_INFINITY))) {
      return Status::malformed;
    }
    result = path;
    return Status::ok;
  }

  const Data& data;
  const Model& model;
  const Config& config;
  size_t index;
  ctc::Target target;

private:
  const uint32_t* indices(size_t slot) const {
    return data.planes[slot].as<const uint32_t>().data;
  }

  Paths slice(size_t slot, size_t local) const {
    return {slab(slot) + 2 * local * model.columns(), target.length + 1};
  }
};

} // namespace aigpu::dnn::rnnt::detail

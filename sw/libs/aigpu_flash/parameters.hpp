// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradients.hpp"

namespace aigpu::flash {

/// d/dc [c tanh(x/c)]. Around zero the linear terms cancel. The series
/// preserves gradients for a large cap applied to small logits.
inline double cap_derivative(double raw, double cap) {
  if (!cap) {
    return 0;
  }
  double x = raw / cap;
  if (__builtin_fabs(x) < 0x1p-6) {
    double square = x * x;
    double terms = (34.0 / 105.0) - (496.0 / 2835.0) * square;
    terms = (-8.0 / 15.0) + square * terms;
    return x * square * ((2.0 / 3.0) + square * terms);
  }
  dnn::Score score;
  dnn::softcap(raw, cap, score);
  return score.value / cap - x * score.derivative;
}

struct alignas(8) Contribution {
  double scale = 0;
  double cap = 0;
  double multiplier = 0;
  double slope = 0;
  uint64_t generation = 0;
  uint64_t pass = 0;
  uint32_t head = 0;
  uint32_t reserved = 0;

  Status check(const Reverse& operation, size_t index) const {
    if (!generation || !pass) {
      return Status::incomplete;
    }
    if (generation != operation.input.rules.generation || pass != operation.pass || head != index) {
      return Status::wrong_order;
    }
    const auto& scoring = operation.input.rules.scoring;
    if (reserved || !__builtin_isfinite(scale) || !__builtin_isfinite(cap)
        || !__builtin_isfinite(multiplier) || !__builtin_isfinite(slope)
        || (!scoring.cap && cap) || (scoring.head_scales.absent() && multiplier)
        || (scoring.slopes.absent() && slope)) {
      return Status::malformed;
    }
    return Status::ok;
  }
};

/// Each head independently reduces its learnable position bias and
/// temperature, and contributes to the shared scale and soft-cap gradients.
struct alignas(8) ParameterSums {
  Prepare input;
  Buffer contributions;

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || contributions.region().overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = records<Contribution>(contributions, input.source.grid().heads);
    if (status != Status::ok) {
      return status;
    }
    return input.overlaps(contributions.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    Interval heads;
    Status status = kernels::partition(input.source.grid().heads, workers, worker, heads);
    if (status != Status::ok || heads.begin == heads.end) {
      return status;
    }
    ReverseReader reader;
    status = ReverseReader::open(input.source, reader);
    if (status != Status::ok) {
      return status;
    }
    auto terms = contributions.as<Contribution>();
    for (size_t head = heads.begin; head < heads.end; ++head) {
      status = sum(reader, head, terms[head]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status sum(const ReverseReader& reader, size_t head, Contribution& output) const {
    const auto& grid = input.source.grid();
    const auto& scoring = input.source.input.rules.scoring;
    dnn::Total multiplier;
    dnn::Total slope;
    dnn::Total cap;
    for (size_t batch = 0; batch < grid.batches; ++batch) {
      for (size_t token = 0; token < grid.queries; ++token) {
        size_t index = grid.query_row({batch, token, head});
        Pullback data;
        Status status = reader.select(index, input.saved(), data);
        if (status != Status::ok) {
          return status;
        }
        status = data.row.visible.visit({0, grid.keys}, [&](size_t key) {
          Derivative derivative;
          Status step = reader.evaluate(data, key, derivative);
          if (step != Status::ok) {
            return step;
          }
          multiplier.add(derivative.d_raw * derivative.dot);
          if (!scoring.slopes.absent()) {
            slope.add(derivative.d_raw * data.row.query.offset(key));
          }
          if (scoring.cap) {
            cap.add(derivative.d_score * cap_derivative(derivative.raw, scoring.cap));
          }
          return Status::ok;
        });
        if (status != Status::ok) {
          return status;
        }
      }
    }
    Contribution result;
    result.head = static_cast<uint32_t>(head);
    result.generation = input.source.input.rules.generation;
    result.pass = input.source.pass;
    result.scale = multiplier.value();
    if (!scoring.head_scales.absent()) {
      result.scale *= scoring.head_scales.as<const float>()[head];
      result.multiplier = multiplier.value() * scoring.scale;
    }
    result.slope = slope.value();
    result.cap = cap.value();
    if (result.check(input.source, head) != Status::ok) {
      return Status::overflow;
    }
    output = result;
    return Status::ok;
  }
};

/// Heads are H x 2 [multiplier, slope]. The shared result is 1 x 2
/// [scale, cap]. A disabled optional parameter has derivative zero.
struct alignas(8) ParameterGradient {
  ParameterSums input;
  Tensor heads;
  Tensor shared;

  size_t elements() const {
    return heads.elements() + shared.elements();
  }

  size_t tasks() const {
    return kernels::maximum(heads.chunks(), shared.chunks());
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || heads.overlaps(region) || shared.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (heads.absent() && shared.absent()) {
      return Status::invalid_argument;
    }
    if (!heads.absent()) {
      status = require_shape(heads, input.input.source.grid().heads, 2, Access::writable);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!shared.absent()) {
      status = row_output(shared, 1, 2);
      if (status != Status::ok) {
        return status;
      }
    }
    if (heads.elements() > SIZE_MAX - shared.elements()) {
      return Status::overflow;
    }
    if (intersects(input, heads) || intersects(input, shared) || heads.overlaps(shared)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (!workers || worker >= workers) {
      return Status::invalid_argument;
    }
    auto values = input.contributions.as<const Contribution>();
    const auto& source = input.input.source;
    if (!worker && !shared.absent()) {
      Status status = combine(values, source, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    if (heads.absent()) {
      return Status::ok;
    }
    tensor::Destinations<1> destination{{&heads}};
    return destination.assign(workers, worker, metrics, [&](size_t row, size_t col, float* output) {
      Status status = values[row].check(source, row);
      if (status != Status::ok) {
        return status;
      }
      return narrow(col == 0 ? values[row].multiplier : values[row].slope, output[0]);
    });
  }

private:
  Status combine(Span<const Contribution> values, const Reverse& source, Metrics& metrics) const {
    dnn::Total scale;
    dnn::Total cap;
    for (size_t head = 0; head < source.grid().heads; ++head) {
      Status status = values[head].check(source, head);
      if (status != Status::ok) {
        return status;
      }
      scale.add(values[head].scale);
      cap.add(values[head].cap);
    }
    float pair[2];
    Status status = narrow(scale.value(), pair[0]);
    if (status != Status::ok) {
      return status;
    }
    status = narrow(cap.value(), pair[1]);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(shared, writer);
    if (status != Status::ok) {
      return status;
    }
    return writer.store({0, 0, 2}, {pair, 2}, metrics);
  }
};

using ParameterReductionLaunch = tensor::Launch<ParameterSums>;
using ParameterLaunch = tensor::Launch<ParameterGradient>;

static_assert(sizeof(Contribution) == 56 && sizeof(ParameterReductionLaunch) == 840);
static_assert(sizeof(ParameterLaunch) == 968);

} // namespace aigpu::flash

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "norm.hpp"

namespace aigpu::dnn {

namespace detail {
class NormGradientTeam;
}

struct alignas(8) Normalize {
  Norm norm;
  Tensor output;
  Tensor pre_norm;
  Buffer state;

  tensor::Destinations<2> targets() const {
    return {{&output, &pre_norm}};
  }

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return norm.overlaps(region) || targets().overlaps(region) || state.region().overlaps(region);
  }

  Status check() const {
    Status status = norm.check();
    if (status != Status::ok) {
      return status;
    }
    if (output.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    status = targets().check(norm.input.rows, norm.input.cols);
    if (status != Status::ok) {
      return status;
    }
    status = norm.check_state(state, true);
    if (status != Status::ok) {
      return status;
    }
    if (norm.overlaps(output) || norm.overlaps(pre_norm)
        || norm.overlaps(state.region()) || targets().overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval lines;
    Status status = kernels::partition(output.rows, workers, worker, lines);
    if (status != Status::ok || lines.begin == lines.end) {
      return status;
    }
    NormReader source;
    status = NormReader::open(norm, source);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<2> writer;
    status = writer.open(targets());
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = lines.begin; row < lines.end; ++row) {
      status = produce(row, source, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  Status produce(size_t row, const NormReader& source, RowWriter<2>& target,
                 Metrics& metrics) const {
    Selection selected;
    Status status = norm.domain.select(row, output.cols, selected);
    if (status != Status::ok) {
      return status;
    }
    status = target.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t group = 0; group < norm.groups; ++group) {
      kernels::Interval part;
      status = norm.interval(group, part);
      if (status != Status::ok) {
        return status;
      }
      NormRecord record;
      status = source.statistics(row, part, selected, record);
      if (status != Status::ok) {
        return status;
      }
      if (!state.absent()) {
        state.as<NormRecord>()[norm.state_index(row, group)] = record;
      }
      for (size_t col = part.begin; col < part.end; ++col) {
        float values[2]{};
        if (selected.includes(col)) {
          status = source.activate(row, col, record, values[1], values[0]);
          if (status != Status::ok) {
            return status;
          }
        }
        status = target.push(values, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return target.finish();
  }
};

/// Shared differentiation inputs for the elementwise and parameter kernels.
/// With no saved records the elementwise kernel recomputes group statistics.
struct alignas(8) NormDerivative {
  Norm norm;
  Tensor upstream;
  Buffer state;

  bool overlaps(Region region) const {
    return norm.overlaps(region) || upstream.overlaps(region) || state.region().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return overlaps(target.data.region()) || overlaps(target.scales.region());
  }

  Status check(bool require_state) const {
    Status status = norm.check();
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(upstream, norm.input.rows, norm.input.cols);
    if (status != Status::ok) {
      return status;
    }
    status = norm.check_state(state, !require_state);
    if (status != Status::ok) {
      return status;
    }
    if (norm.overlaps(state.region()) || upstream.overlaps(state.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status retrieve(const NormReader& source, size_t row, size_t group, kernels::Interval part,
                  const Selection& selected, NormRecord& output) const {
    if (state.absent()) {
      return source.statistics(row, part, selected, output);
    }
    const auto& record = state.as<const NormRecord>()[norm.state_index(row, group)];
    size_t count = selected.intersect(part.begin, part.end).count();
    Status status = record.check(row, part, count, norm.epsilon, norm.kind);
    if (status == Status::ok) {
      output = record;
    }
    return status;
  }
};

/// Two sufficient statistics per group determine all input derivatives.
struct NormSums {
  Total weighted;
  Total projection;

  void add(double derivative, double normalized) {
    weighted.add(derivative);
    projection.add(derivative * normalized);
  }

  Status merge(const NormSums& other) {
    weighted.merge(other.weighted);
    projection.merge(other.projection);
    return weighted.valid() && projection.valid() ? Status::ok : Status::overflow;
  }

  double reverse(const NormRecord& record, double derivative, double normalized) const {
    double correction = normalized * projection.value();
    if (record.kind == Normalization::layer) {
      correction += weighted.value();
    }
    return record.inverse * (derivative - correction / record.count);
  }
};

/// Optional extra is the upstream derivative from a separate consumer of
/// the pre-normalization residual stream. d_sum includes that contribution.
struct alignas(8) NormalizeBackward {
  NormDerivative source;
  Tensor extra;
  Tensor d_input;
  Tensor d_residual;
  Tensor d_gate;
  Tensor d_sum;

  tensor::Destinations<4> targets() const {
    return {{&d_input, &d_residual, &d_gate, &d_sum}};
  }

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || extra.overlaps(region) || targets().overlaps(region);
  }

  Status check() const {
    Status status = source.check(false);
    if (status != Status::ok) {
      return status;
    }
    const auto& norm = source.norm;
    if (d_input.layout != Layout::row_major) {
      return Status::invalid_layout;
    }
    if ((!d_residual.absent() && norm.residual.absent())
        || (!d_gate.absent() && norm.gate.absent())) {
      return Status::invalid_argument;
    }
    if (!extra.absent()) {
      status = require_shape(extra, norm.input.rows, norm.input.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    auto outputs = targets();
    status = outputs.check(norm.input.rows, norm.input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (outputs.overlaps(extra)) {
      return Status::overlap;
    }
    for (const Tensor* output : outputs.views) {
      if (source.overlaps(*output)) {
        return Status::overlap;
      }
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval lines;
    Status status = kernels::partition(d_input.rows, workers, worker, lines);
    if (status != Status::ok || lines.begin == lines.end) {
      return status;
    }
    Inputs inputs;
    status = inputs.open(*this);
    if (status != Status::ok) {
      return status;
    }
    RowWriter<4> writer;
    status = writer.open(targets());
    if (status != Status::ok) {
      return status;
    }
    for (size_t row = lines.begin; row < lines.end; ++row) {
      status = produce(inputs, row, writer, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  friend class detail::NormGradientTeam;

  struct Point {
    double derivative = 0;
    double normalized = 0;
    double gate = 0;
  };

  struct Inputs {
    NormReader forward;
    tensor::Reader gradient;
    tensor::Reader extra;

    Status open(const NormalizeBackward& operation) {
      Status status = NormReader::open(operation.source.norm, forward);
      if (status == Status::ok) {
        status = tensor::Reader::open(operation.source.upstream, gradient);
      }
      if (status == Status::ok && !operation.extra.absent()) {
        status = tensor::Reader::open(operation.extra, extra);
      }
      return status;
    }

    Status open(const NormalizeBackward&&) = delete;

    Status read(size_t row, size_t col, const NormRecord& record, Point& point) const {
      float raw;
      Status status = forward.normalize(row, col, record, raw, point.normalized);
      if (status != Status::ok) {
        return status;
      }
      float dy;
      status = gradient.read(row, col, dy);
      if (status != Status::ok) {
        return status;
      }
      double gain;
      double bias;
      status = forward.affine(col, gain, bias);
      if (status != Status::ok) {
        return status;
      }
      float multiplier;
      status = forward.gate(row, col, multiplier);
      if (status != Status::ok) {
        return status;
      }
      point.derivative = static_cast<double>(dy) * multiplier * gain;
      point.gate = dy * (point.normalized * gain + bias);
      return Status::ok;
    }
  };

  Status derivatives(const Inputs& inputs, const NormSums& sums, const NormRecord& record,
                     size_t row, size_t col, float (&values)[4]) const {
    Point point;
    Status status = inputs.read(row, col, record, point);
    if (status != Status::ok) {
      return status;
    }
    double sum = sums.reverse(record, point.derivative, point.normalized);
    if (!extra.absent()) {
      float additional;
      status = inputs.extra.read(row, col, additional);
      if (status != Status::ok) {
        return status;
      }
      sum += additional;
    }
    status = narrow(sum * source.norm.alpha, values[0]);
    if (status != Status::ok) {
      return status;
    }
    if (!d_residual.absent()) {
      status = narrow(sum * source.norm.beta, values[1]);
      if (status != Status::ok) {
        return status;
      }
    }
    if (!d_gate.absent()) {
      status = narrow(point.gate, values[2]);
      if (status != Status::ok) {
        return status;
      }
    }
    return d_sum.absent() ? Status::ok : narrow(sum, values[3]);
  }

  Status produce(const Inputs& inputs, size_t row, RowWriter<4>& writer, Metrics& metrics) const {
    const auto& norm = source.norm;
    Selection selected;
    Status status = norm.domain.select(row, d_input.cols, selected);
    if (status != Status::ok) {
      return status;
    }
    status = writer.start(row);
    if (status != Status::ok) {
      return status;
    }
    for (size_t group = 0; group < norm.groups; ++group) {
      kernels::Interval part;
      status = norm.interval(group, part);
      if (status != Status::ok) {
        return status;
      }
      NormRecord record;
      status = source.retrieve(inputs.forward, row, group, part, selected, record);
      if (status != Status::ok) {
        return status;
      }
      NormSums sums;
      for (size_t col = part.begin; col < part.end; ++col) {
        if (selected.includes(col)) {
          Point point;
          status = inputs.read(row, col, record, point);
          if (status != Status::ok) {
            return status;
          }
          sums.add(point.derivative, point.normalized);
        }
      }
      for (size_t col = part.begin; col < part.end; ++col) {
        float values[4]{};
        if (selected.includes(col)) {
          status = derivatives(inputs, sums, record, row, col, values);
          if (status != Status::ok) {
            return status;
          }
        }
        status = writer.push(values, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return writer.finish();
  }
};

/// Reduce independent affine parameter gradients in deterministic row
/// order. Saved statistics avoid rereading every feature of the group.
struct alignas(8) NormParameters {
  NormDerivative source;
  Tensor d_gain;
  Tensor d_bias;

  tensor::Destinations<2> targets() const {
    return {{&d_gain, &d_bias}};
  }

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return source.overlaps(region) || targets().overlaps(region);
  }

  Status check() const {
    Status status = source.check(true);
    if (status != Status::ok) {
      return status;
    }
    status = targets().check(1, source.norm.input.cols);
    if (status != Status::ok) {
      return status;
    }
    if (source.overlaps(d_gain) || source.overlaps(d_bias)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    NormReader input;
    tensor::Reader upstream;
    Status status = NormReader::open(source.norm, input);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(source.upstream, upstream);
    if (status != Status::ok) {
      return status;
    }
    return targets().assign(workers, worker, metrics, [&](size_t, size_t col, float* values) {
      return accumulate(input, upstream, col, values);
    });
  }

private:
  Status accumulate(const NormReader& input, const tensor::Reader& upstream,
                    size_t col, float* values) const {
    const auto& norm = source.norm;
    size_t group = norm.group_at(col);
    kernels::Interval part;
    Status status = norm.interval(group, part);
    if (status != Status::ok) {
      return status;
    }
    Total gain;
    Total bias;
    for (size_t row = 0; row < norm.input.rows; ++row) {
      Selection selected;
      status = norm.domain.select(row, norm.input.cols, selected);
      if (status != Status::ok) {
        return status;
      }
      if (!selected.includes(col)) {
        continue;
      }
      NormRecord record;
      status = source.retrieve(input, row, group, part, selected, record);
      if (status != Status::ok) {
        return status;
      }
      float value;
      double normalized;
      status = input.normalize(row, col, record, value, normalized);
      if (status != Status::ok) {
        return status;
      }
      float gate;
      status = input.gate(row, col, gate);
      if (status != Status::ok) {
        return status;
      }
      float dy;
      status = upstream.read(row, col, dy);
      if (status != Status::ok) {
        return status;
      }
      double derivative = static_cast<double>(gate) * dy;
      gain.add(derivative * normalized);
      bias.add(derivative);
    }
    status = narrow(gain.value(), values[0]);
    if (status != Status::ok || d_bias.absent()) {
      return status;
    }
    return narrow(bias.value(), values[1]);
  }
};

using NormalizeRows = tensor::Launch<Normalize>;
using DifferentiateNorm = tensor::Launch<NormalizeBackward>;
using NormGradients = tensor::Launch<NormParameters>;

static_assert(sizeof(NormDerivative) == 384 && sizeof(NormalizeRows) == 488);
static_assert(sizeof(DifferentiateNorm) == 744 && sizeof(NormGradients) == 552);

} // namespace aigpu::dnn

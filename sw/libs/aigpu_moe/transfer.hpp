// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "map.hpp"

namespace aigpu::moe {

enum class Weighting : uint8_t {
  identity,
  route
};

/// Common contract for dispatch and collection. Both operations can
/// additionally accumulate a matrix in the destination domain.
struct alignas(8) Transfer {
  Tensor input;
  Tensor output;
  Tensor residual;
  float alpha = 1;
  float beta = 0;
  Weighting weighting = Weighting::identity;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region other) const {
    return input.overlaps(other) || output.overlaps(other) || residual.overlaps(other);
  }

  Status check(const Map& map, bool scatter) const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    if (weighting != Weighting::identity && weighting != Weighting::route) {
      return Status::unsupported;
    }
    if (!kernels::finite(alpha) || !kernels::finite(beta)) {
      return Status::nonfinite;
    }
    if ((beta == 0) != residual.absent()) {
      return Status::invalid_argument;
    }
    size_t source = scatter ? map.spec.tokens : map.spec.rows();
    size_t target = scatter ? map.spec.rows() : map.spec.tokens;
    status = dnn::require_shape(input, source, output.cols);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(output, target, input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (!residual.absent()) {
      status = dnn::require_shape(residual, target, input.cols);
      if (status != Status::ok) {
        return status;
      }
    }
    if (output.overlaps(input) || output.overlaps(residual) || map.overlaps(output)) {
      return Status::overlap;
    }
    return Status::ok;
  }
};

namespace detail {

class Transport {
public:
  Status open(const Transfer& spec, const Map& map) {
    Status status = Reader::open(map, route_);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Reader::open(spec.input, input_);
    if (status != Status::ok) {
      return status;
    }
    if (!spec.residual.absent()) {
      status = tensor::Reader::open(spec.residual, residual_);
      if (status != Status::ok) {
        return status;
      }
    }
    spec_ = &spec;
    top_ = map.spec.top;
    return Status::ok;
  }

  Status open(const Transfer&&, const Map&) = delete;
  Status open(const Transfer&, const Map&&) = delete;

  Status send(size_t row, size_t column, float& output) const {
    Row owner;
    float weight;
    Status status = route_.owner(row, owner, weight);
    if (status != Status::ok) {
      return status;
    }
    // Padding is always reset, including when beta is nonzero.
    if (owner.padding()) {
      output = 0;
      return Status::ok;
    }
    float value;
    status = input_.read(owner.token, column, value);
    if (status != Status::ok) {
      return status;
    }
    return finish(row, column, double(value) * factor(weight), output);
  }

  Status receive(size_t token, size_t column, float& output) const {
    dnn::Total sum;
    for (size_t rank = 0; rank < top_; ++rank) {
      Assignment item;
      Status status = route_.lookup(token, rank, item);
      if (status != Status::ok) {
        return status;
      }
      if (!item.accepted()) {
        continue;
      }
      float value;
      status = input_.read(item.row, column, value);
      if (status != Status::ok) {
        return status;
      }
      sum.add(double(value) * factor(item.weight));
    }
    return finish(token, column, sum.value(), output);
  }

private:
  Reader route_;
  tensor::Reader input_;
  tensor::Reader residual_;
  const Transfer* spec_ = nullptr;
  size_t top_ = 0;

  double factor(float weight) const {
    return spec_->weighting == Weighting::route ? weight : 1;
  }

  Status finish(size_t row, size_t column, double sum, float& output) const {
    double value = spec_->alpha * sum;
    if (spec_->beta != 0) {
      float residual;
      Status status = residual_.read(row, column, residual);
      if (status != Status::ok) {
        return status;
      }
      value += double(residual) * spec_->beta;
    }
    return dnn::narrow(value, output);
  }
};

} // namespace detail

/// The transpose pair uses identical row links in both directions.
/// Plain scatter and weighted collection implement the forward pass.
/// Weighted scatter and plain collection give its vector pullbacks.
template <bool Dispatch>
struct alignas(8) Movement {
  Map map;
  Transfer data;

  size_t elements() const {
    return data.elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || data.overlaps(region);
  }

  Status check() const {
    return data.check(map, Dispatch);
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    detail::Transport transport;
    Status status = transport.open(data, map);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> target{{&data.output}};
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      if constexpr (Dispatch) {
        return transport.send(row, col, cell[0]);
      } else {
        return transport.receive(row, col, cell[0]);
      }
    });
  }
};

using Scatter = Movement<true>;
using Combine = Movement<false>;

/// Differentiate the weighted sum with respect to its coefficients.
/// Each output is a dot product of one accepted expert result and its
/// originating token's gradient. Rejected choices always give zero.
struct alignas(8) WeightGradient {
  Map map;
  Tensor experts;
  Tensor upstream;
  Tensor output;
  float alpha = 1;
  uint32_t reserved = 0;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || experts.overlaps(region)
        || upstream.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    if (reserved || !kernels::finite(alpha)) {
      return Status::invalid_argument;
    }
    status = dnn::require_shape(experts, map.spec.rows(), upstream.cols);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(upstream, map.spec.tokens, experts.cols);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(output, map.spec.tokens, map.spec.top, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (map.overlaps(output) || output.overlaps(experts) || output.overlaps(upstream)) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Reader routes;
    Status status = Reader::open(map, routes);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader values;
    status = tensor::Reader::open(experts, values);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader gradient;
    status = tensor::Reader::open(upstream, gradient);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> target{{&output}};
    return target.assign(workers, worker, metrics, [&](size_t token, size_t rank, float* cell) {
      Assignment item;
      Status step = routes.lookup(token, rank, item);
      if (step != Status::ok) {
        return step;
      }
      if (!item.accepted()) {
        cell[0] = 0;
        return Status::ok;
      }
      dnn::Total sum;
      for (size_t i = 0; i < experts.cols; ++i) {
        float value;
        step = values.read(item.row, i, value);
        if (step != Status::ok) {
          return step;
        }
        float dy;
        step = gradient.read(token, i, dy);
        if (step != Status::ok) {
          return step;
        }
        sum.add(double(value) * dy);
      }
      return dnn::narrow(alpha * sum.value(), cell[0]);
    });
  }
};

using ScatterLaunch = tensor::Launch<Scatter>;
using CombineLaunch = tensor::Launch<Combine>;
using WeightGradientLaunch = tensor::Launch<WeightGradient>;

} // namespace aigpu::moe

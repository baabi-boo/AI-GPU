// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::moe::experts {

/// Backpropagate through the down matrix and both branches of the
/// gated activation. Each row is already weighted by its forward
/// route and the outer coefficient of the mixture.
struct alignas(8) GatePullback {
  Map map;
  Geometry geometry;
  Parameter down;
  Tensor upstream;
  Tensor gate;
  Tensor up;
  Tensor dgate;
  Tensor dup;

  tensor::Destinations<2> targets() const & {
    return {{&dgate, &dup}};
  }

  tensor::Destinations<2> targets() const && = delete;

  size_t elements() const {
    return targets().elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || down.overlaps(region) || upstream.overlaps(region)
        || gate.overlaps(region) || up.overlaps(region) || targets().overlaps(region);
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    status = geometry.check(map.spec);
    if (status != Status::ok) {
      return status;
    }
    auto widths = geometry.widths;
    status = down.check(map.spec.experts, widths.output, widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    size_t rows = map.spec.rows();
    status = dnn::require_shape(upstream, rows, widths.output);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(gate, rows, widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(up, rows, widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    if (dup.absent()) {
      return Status::invalid_argument;
    }
    status = targets().check(rows, widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    if (map.overlaps(dgate) || map.overlaps(dup) || down.overlaps(dgate)
        || down.overlaps(dup) || targets().overlaps(upstream)
        || targets().overlaps(gate) || targets().overlaps(up)) {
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
    Projection weights;
    status = Projection::open(down, map.spec.experts, weights);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader source;
    status = tensor::Reader::open(upstream, source);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader first;
    status = tensor::Reader::open(gate, first);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader second;
    status = tensor::Reader::open(up, second);
    if (status != Status::ok) {
      return status;
    }
    Row owner;
    return targets().assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      if (owner.row != row) {
        float unused;
        Status step = routes.owner(row, owner, unused);
        if (step != Status::ok) {
          return step;
        }
      }
      if (owner.padding()) {
        cell[0] = cell[1] = 0;
        return Status::ok;
      }
      return evaluate(weights, source, first, second, owner, col, cell);
    });
  }

private:
  Status evaluate(const Projection& weights, const tensor::Reader& source,
                  const tensor::Reader& first, const tensor::Reader& second,
                  Row owner, size_t channel, float* cell) const {
    float a;
    Status status = first.read(owner.row, channel, a);
    if (status != Status::ok) {
      return status;
    }
    float b;
    status = second.read(owner.row, channel, b);
    if (status != Status::ok) {
      return status;
    }
    GatedValue slopes;
    status = geometry.activation.evaluate<true>(a, b, slopes);
    if (status != Status::ok) {
      return status;
    }
    dnn::Total sum;
    for (size_t i = 0; i < geometry.widths.output; ++i) {
      float dy;
      status = source.read(owner.row, i, dy);
      if (status != Status::ok) {
        return status;
      }
      float weight;
      status = weights.read(owner.expert, i, channel, weight);
      if (status != Status::ok) {
        return status;
      }
      sum.add(double(dy) * weight);
    }
    status = dnn::narrow(sum.value() * slopes.gate_slope, cell[0]);
    if (status != Status::ok) {
      return status;
    }
    return dnn::narrow(sum.value() * slopes.up_slope, cell[1]);
  }
};

using GatePullbackLaunch = tensor::Launch<GatePullback>;

} // namespace aigpu::moe::experts

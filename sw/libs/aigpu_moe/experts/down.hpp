// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::moe::experts {

enum class Destination : uint8_t {
  combined,
  packed
};

/// Combine before rounding to the output encoding or retain the full
/// per-expert outputs for independent reduction and coefficient gradients.
struct alignas(8) Down {
  Map map;
  Widths widths;
  Tensor product;
  Parameter down;
  Tensor output;
  Tensor residual;
  float alpha = 1;
  float beta = 0;
  Destination destination = Destination::combined;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || product.overlaps(region) || down.overlaps(region)
        || residual.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    status = widths.check(map.spec);
    if (status != Status::ok) {
      return status;
    }
    if (destination != Destination::combined && destination != Destination::packed) {
      return Status::unsupported;
    }
    if (!kernels::finite(alpha) || !kernels::finite(beta)) {
      return Status::nonfinite;
    }
    if ((beta == 0) != residual.absent()) {
      return Status::invalid_argument;
    }
    if (destination == Destination::packed && (alpha != 1 || beta != 0)) {
      return Status::invalid_argument;
    }
    status = dnn::require_shape(product, map.spec.rows(), widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    status = down.check(map.spec.experts, widths.output, widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    if (!residual.absent()) {
      status = dnn::require_shape(residual, map.spec.tokens, widths.output);
      if (status != Status::ok) {
        return status;
      }
    }
    size_t rows = destination == Destination::packed ? map.spec.rows() : map.spec.tokens;
    status = dnn::require_shape(output, rows, widths.output, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (map.overlaps(output) || product.overlaps(output)
        || down.overlaps(output) || residual.overlaps(output)) {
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
    tensor::Reader hidden;
    status = tensor::Reader::open(product, hidden);
    if (status != Status::ok) {
      return status;
    }
    Projection weights;
    status = Projection::open(down, map.spec.experts, weights);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader skip;
    if (!residual.absent()) {
      status = tensor::Reader::open(residual, skip);
      if (status != Status::ok) {
        return status;
      }
    }
    tensor::Destinations<1> target{{&output}};
    if (destination == Destination::packed) {
      Row owner;
      return target.assign(workers, worker, metrics, [&](size_t row, size_t column, float* cell) {
        if (owner.row != row) {
          float unused;
          Status step = routes.owner(row, owner, unused);
          if (step != Status::ok) {
            return step;
          }
        }
        if (owner.padding()) {
          cell[0] = 0;
          return Status::ok;
        }
        return dot(hidden, weights, owner.expert, row, column, cell[0]);
      });
    }
    return target.assign(workers, worker, metrics, [&](size_t token, size_t column, float* cell) {
      dnn::Total sum;
      for (size_t rank = 0; rank < map.spec.top; ++rank) {
        Assignment item;
        Status step = routes.lookup(token, rank, item);
        if (step != Status::ok) {
          return step;
        }
        if (!item.accepted()) {
          continue;
        }
        float value;
        step = dot(hidden, weights, item.expert, item.row, column, value);
        if (step != Status::ok) {
          return step;
        }
        sum.add(double(value) * item.weight);
      }
      double mixed = alpha * sum.value();
      if (!residual.absent()) {
        float extra;
        Status step = skip.read(token, column, extra);
        if (step != Status::ok) {
          return step;
        }
        mixed += double(beta) * extra;
      }
      return dnn::narrow(mixed, cell[0]);
    });
  }

private:
  Status dot(const tensor::Reader& hidden, const Projection& weights, size_t expert,
             size_t row, size_t column, float& output_value) const {
    float sum;
    Status status = weights.start(expert, column, sum);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < widths.hidden; ++i) {
      float x;
      status = hidden.read(row, i, x);
      if (status != Status::ok) {
        return status;
      }
      float w;
      status = weights.read(expert, column, i, w);
      if (status != Status::ok) {
        return status;
      }
      sum = __builtin_fmaf(x, w, sum);
    }
    if (!kernels::finite(sum)) {
      return Status::overflow;
    }
    output_value = sum;
    return Status::ok;
  }
};

using DownLaunch = tensor::Launch<Down>;

} // namespace aigpu::moe::experts

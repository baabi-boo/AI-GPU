// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "contract.hpp"

namespace aigpu::moe::experts {

enum class Source : uint8_t {
  tokens,
  packed
};

/// The two preactivations are optional for inference and can be saved
/// alongside the gated output in a single forward traversal.
struct alignas(8) Hidden {
  Tensor product;
  Tensor gate;
  Tensor up;

  bool recorded() const {
    return !gate.absent() && !up.absent();
  }

  tensor::Destinations<3> targets() const & {
    return {{&product, &gate, &up}};
  }

  tensor::Destinations<3> targets() const && = delete;

  bool overlaps(Region region) const {
    return targets().overlaps(region);
  }

  bool overlaps(const Tensor& target) const {
    return targets().overlaps(target);
  }

  bool overlaps(const Parameter& parameter) const {
    return overlaps(parameter.matrix) || overlaps(parameter.bias);
  }

  Status check(size_t rows, size_t width) const {
    if (gate.absent() != up.absent()) {
      return Status::invalid_argument;
    }
    return targets().check(rows, width);
  }
};

/// The two affine projections share one input read. Reading by token
/// folds the dispatch gather into the projection, while packed inputs
/// allow a preceding explicit scatter and its own quantization policy.
struct alignas(8) Expand {
  Map map;
  Geometry geometry;
  Tensor input;
  Parameter gate;
  Parameter up;
  Hidden output;
  Source source = Source::tokens;

  size_t elements() const {
    return output.targets().elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || input.overlaps(region) || gate.overlaps(region)
        || up.overlaps(region) || output.overlaps(region);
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
    if (source != Source::tokens && source != Source::packed) {
      return Status::unsupported;
    }
    size_t rows = source == Source::tokens ? map.spec.tokens : map.spec.rows();
    auto widths = geometry.widths;
    status = dnn::require_shape(input, rows, widths.input);
    if (status != Status::ok) {
      return status;
    }
    status = gate.check(map.spec.experts, widths.hidden, widths.input);
    if (status != Status::ok) {
      return status;
    }
    status = up.check(map.spec.experts, widths.hidden, widths.input);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(map.spec.rows(), widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(input) || output.overlaps(gate) || output.overlaps(up)
        || map.overlaps(output.product) || map.overlaps(output.gate) || map.overlaps(output.up)) {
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
    tensor::Reader features;
    status = tensor::Reader::open(input, features);
    if (status != Status::ok) {
      return status;
    }
    Projection first;
    status = Projection::open(gate, map.spec.experts, first);
    if (status != Status::ok) {
      return status;
    }
    Projection second;
    status = Projection::open(up, map.spec.experts, second);
    if (status != Status::ok) {
      return status;
    }
    Row owner;
    return output.targets().assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      if (owner.row != row) {
        float unused;
        Status step = routes.owner(row, owner, unused);
        if (step != Status::ok) {
          return step;
        }
      }
      if (owner.padding()) {
        cell[0] = cell[1] = cell[2] = 0;
        return Status::ok;
      }
      return evaluate(features, first, second, owner, col, cell);
    });
  }

private:
  Status evaluate(const tensor::Reader& features, const Projection& first,
                  const Projection& second, Row owner, size_t channel, float* cell) const {
    float a;
    Status status = first.start(owner.expert, channel, a);
    if (status != Status::ok) {
      return status;
    }
    float b;
    status = second.start(owner.expert, channel, b);
    if (status != Status::ok) {
      return status;
    }
    size_t row = source == Source::tokens ? owner.token : owner.row;
    for (size_t i = 0; i < geometry.widths.input; ++i) {
      float x;
      status = features.read(row, i, x);
      if (status != Status::ok) {
        return status;
      }
      float w;
      status = first.read(owner.expert, channel, i, w);
      if (status != Status::ok) {
        return status;
      }
      a = __builtin_fmaf(x, w, a);
      status = second.read(owner.expert, channel, i, w);
      if (status != Status::ok) {
        return status;
      }
      b = __builtin_fmaf(x, w, b);
    }
    GatedValue result;
    status = geometry.activation.evaluate<false>(a, b, result);
    if (status != Status::ok) {
      return status;
    }
    cell[0] = result.product;
    cell[1] = a;
    cell[2] = b;
    return Status::ok;
  }
};

using ExpandLaunch = tensor::Launch<Expand>;

} // namespace aigpu::moe::experts

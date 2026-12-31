// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "expand.hpp"

namespace aigpu::moe::experts {

/// Differentiate one expert projection. Incoming rows are in the
/// assigned expert order. For dispatch from tokens the input operand
/// is indexed through the inverse route, keeping dW independent of
/// how much padding is used at the end of each segment.
struct alignas(8) ParameterGradient {
  Map map;
  Tensor input;
  Tensor upstream;
  Parameter output;
  Source source = Source::tokens;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || input.overlaps(region)
        || upstream.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = map.check();
    if (status != Status::ok) {
      return status;
    }
    if (source != Source::tokens && source != Source::packed) {
      return Status::unsupported;
    }
    size_t rows = source == Source::tokens ? map.spec.tokens : map.spec.rows();
    status = dnn::require_shape(input, rows, input.cols);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(upstream, map.spec.rows(), upstream.cols);
    if (status != Status::ok) {
      return status;
    }
    status = output.check(map.spec.experts, upstream.cols, input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    size_t count;
    if (!kernels::checked_add(output.matrix.elements(), output.bias.elements(), count)) {
      return Status::overflow;
    }
    if (output.overlaps(input) || output.overlaps(upstream)
        || map.overlaps(output.matrix) || map.overlaps(output.bias)) {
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
    tensor::Reader source_data;
    status = tensor::Reader::open(input, source_data);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader incoming;
    status = tensor::Reader::open(upstream, incoming);
    if (status != Status::ok) {
      return status;
    }
    Range segment;
    tensor::Destinations<1> matrix{{&output.matrix}};
    status = matrix.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      size_t expert = row / upstream.cols;
      size_t channel = row % upstream.cols;
      if (expert != segment.expert) {
        Status step = routes.range(expert, segment);
        if (step != Status::ok) {
          return step;
        }
      }
      return reduce(routes, source_data, incoming, segment, channel, col, false, cell[0]);
    });
    if (status != Status::ok || output.bias.absent()) {
      return status;
    }
    tensor::Destinations<1> bias{{&output.bias}};
    return bias.assign(workers, worker, metrics, [&](size_t expert, size_t channel, float* cell) {
      if (expert != segment.expert) {
        Status step = routes.range(expert, segment);
        if (step != Status::ok) {
          return step;
        }
      }
      return reduce(routes, source_data, incoming, segment, channel, 0, true, cell[0]);
    });
  }

private:
  Status reduce(const Reader& routes, const tensor::Reader& source_data,
                const tensor::Reader& incoming, const Range& segment,
                size_t channel, size_t col, bool bias, float& value) const {
    dnn::Total sum;
    for (size_t i = 0; i < segment.count; ++i) {
      size_t row = segment.first + i;
      Row owner;
      float unused;
      Status status = routes.owner(row, owner, unused);
      if (status != Status::ok) {
        return status;
      }
      if (owner.padding() || owner.expert != segment.expert) {
        return Status::malformed;
      }
      float gradient;
      status = incoming.read(row, channel, gradient);
      if (status != Status::ok) {
        return status;
      }
      if (bias) {
        sum.add(gradient);
      } else {
        size_t coordinate = source == Source::tokens ? owner.token : row;
        float feature;
        status = source_data.read(coordinate, col, feature);
        if (status != Status::ok) {
          return status;
        }
        sum.add(double(gradient) * feature);
      }
    }
    return dnn::narrow(sum.value(), value);
  }
};

using ParameterGradientLaunch = tensor::Launch<ParameterGradient>;

} // namespace aigpu::moe::experts

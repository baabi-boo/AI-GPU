// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "expand.hpp"

namespace aigpu::moe::experts {

/// Compute one independent sum for every input coordinate. A separate
/// gradient may be added before conversion to include an identity path.
struct alignas(8) InputGradient {
  Map map;
  Widths widths;
  Parameter gate;
  Parameter up;
  Tensor dgate;
  Tensor dup;
  Tensor output;
  Tensor extra;
  float scale = 0;
  Source source = Source::tokens;

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return map.overlaps(region) || gate.overlaps(region) || up.overlaps(region)
        || dgate.overlaps(region) || dup.overlaps(region) || output.overlaps(region)
        || extra.overlaps(region);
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
    if (source != Source::tokens && source != Source::packed) {
      return Status::unsupported;
    }
    status = gate.check(map.spec.experts, widths.hidden, widths.input);
    if (status != Status::ok) {
      return status;
    }
    status = up.check(map.spec.experts, widths.hidden, widths.input);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(dgate, map.spec.rows(), widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    status = dnn::require_shape(dup, map.spec.rows(), widths.hidden);
    if (status != Status::ok) {
      return status;
    }
    size_t rows = source == Source::tokens ? map.spec.tokens : map.spec.rows();
    status = dnn::require_shape(output, rows, widths.input, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (!kernels::finite(scale) || (scale == 0) != extra.absent()) {
      return Status::invalid_argument;
    }
    if (!extra.absent()) {
      status = dnn::require_shape(extra, rows, widths.input);
      if (status != Status::ok) {
        return status;
      }
    }
    if (map.overlaps(output) || gate.overlaps(output) || up.overlaps(output)
        || dgate.overlaps(output) || dup.overlaps(output) || extra.overlaps(output)) {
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
    Contributions branches;
    status = branches.open(gate, up, dgate, dup, map.spec.experts);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader skip;
    if (!extra.absent()) {
      status = tensor::Reader::open(extra, skip);
      if (status != Status::ok) {
        return status;
      }
    }
    tensor::Destinations<1> target{{&output}};
    return target.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      dnn::Total sum;
      Status step = accumulate(routes, branches, row, col, sum);
      if (step != Status::ok) {
        return step;
      }
      if (!extra.absent()) {
        float value;
        step = skip.read(row, col, value);
        if (step != Status::ok) {
          return step;
        }
        sum.add(double(value) * scale);
      }
      return dnn::narrow(sum.value(), cell[0]);
    });
  }

private:
  /// Contributions from two transposed projections at a single input
  /// coordinate. The gradient of each hidden branch already includes its
  /// dispatch coefficient. Never multiply by the route a second time.
  class Contributions {
  public:
    Status open(const Parameter& gate, const Parameter& up, const Tensor& dgate,
                const Tensor& dup, size_t experts) {
      Status status = Projection::open(gate, experts, first_);
      if (status != Status::ok) {
        return status;
      }
      status = Projection::open(up, experts, second_);
      if (status != Status::ok) {
        return status;
      }
      status = tensor::Reader::open(dgate, left_);
      if (status != Status::ok) {
        return status;
      }
      status = tensor::Reader::open(dup, right_);
      if (status == Status::ok) {
        channels_ = dgate.cols;
      }
      return status;
    }

    Status add(size_t expert, size_t row, size_t col, dnn::Total& sum) const {
      if (!channels_) {
        return Status::invalid_argument;
      }
      for (size_t i = 0; i < channels_; ++i) {
        float value;
        Status status = left_.read(row, i, value);
        if (status != Status::ok) {
          return status;
        }
        float coefficient;
        status = first_.read(expert, i, col, coefficient);
        if (status != Status::ok) {
          return status;
        }
        sum.add(double(value) * coefficient);
        status = right_.read(row, i, value);
        if (status != Status::ok) {
          return status;
        }
        status = second_.read(expert, i, col, coefficient);
        if (status != Status::ok) {
          return status;
        }
        sum.add(double(value) * coefficient);
      }
      return Status::ok;
    }

  private:
    Projection first_;
    Projection second_;
    tensor::Reader left_;
    tensor::Reader right_;
    size_t channels_ = 0;
  };

  Status accumulate(const Reader& routes, const Contributions& branches,
                    size_t row, size_t col, dnn::Total& sum) const {
    if (source == Source::packed) {
      Row owner;
      float unused;
      Status status = routes.owner(row, owner, unused);
      if (status != Status::ok || owner.padding()) {
        return status;
      }
      return branches.add(owner.expert, row, col, sum);
    }
    for (size_t rank = 0; rank < map.spec.top; ++rank) {
      Assignment item;
      Status status = routes.lookup(row, rank, item);
      if (status != Status::ok) {
        return status;
      }
      if (item.accepted()) {
        status = branches.add(item.expert, item.row, col, sum);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

using InputGradientLaunch = tensor::Launch<InputGradient>;

} // namespace aigpu::moe::experts

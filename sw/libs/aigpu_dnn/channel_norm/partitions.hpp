// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "arithmetic.hpp"

namespace aigpu::dnn::channel_norm::detail {

/// Use the exact same mask and partition boundaries for centered
/// moments and covariance terms. Partials are independent within a
/// pass, so workers never race to update a shared statistic.
template <bool Adjoint>
class Block {
public:
  Block(const Data& data, const Geometry& shape, const Inputs& inputs)
      : data_(data), shape_(shape), inputs_(inputs), gradients_(data.temporary(ActivationGradient)),
        partials_(data.temporary(Partials)), stride_(data.model.partial_words()) {}

  Status run(size_t task) const {
    Interval range;
    Status status = shape_.slice(task, range);
    if (status != Status::ok) {
      return status;
    }
    size_t key = task / shape_.partitions;
    Partial value;
    if constexpr (Adjoint) {
      status = Partial::load(partials_, stride_, task, range.end - range.begin, value);
      if (status != Status::ok) {
        return status;
      }
    }

    double count = 0;
    Total total;
    for (size_t i = range.begin; i < range.end; ++i) {
      auto cell = shape_.observation(key, i);
      bool active;
      status = data_.enabled(Model::Enabled, shape_.point(cell), active);
      if (status != Status::ok) {
        return status;
      }
      if (active) {
        ++count;
        if (!shape_.rms) {
          if constexpr (Adjoint) {
            total.merge(weighted(cell));
          } else {
            total.add(inputs_.x[shape_.position(cell)]);
          }
        }
      }
    }
    if constexpr (Adjoint) {
      if (count != value.count) {
        return Status::wrong_order;
      }
      value.gradient = divide(total, count);
    } else {
      value.count = count;
      value.mean = divide(total, count);
    }

    // A second pass avoids cancellation in E[x²] - E[x]² for
    // high-offset, nearly constant input channels.
    Total sum;
    for (size_t i = range.begin; i < range.end; ++i) {
      auto cell = shape_.observation(key, i);
      bool active;
      status = data_.enabled(Model::Enabled, shape_.point(cell), active);
      if (status != Status::ok) {
        return status;
      }
      if (active) {
        Total centered = subtract({inputs_.x[shape_.position(cell)]}, value.mean);
        if constexpr (Adjoint) {
          sum.merge(product(centered, subtract(weighted(cell), value.gradient)));
        } else {
          sum.merge(product(centered, centered));
        }
      }
    }
    value.centered = compact(sum);
    return value.save(partials_, stride_, task);
  }

private:
  const Data& data_;
  const Geometry& shape_;
  const Inputs& inputs_;
  Span<double> gradients_;
  Span<double> partials_;
  size_t stride_;

  Total weighted(const Element& cell) const {
    Total p;
    ffn::multiply(p, gradients_[shape_.position(cell)], inputs_.scale(cell.channel));
    return p;
  }
};

template <bool Adjoint>
struct Partition {
  static bool required(const Model& m) {
    return Adjoint ? m.project() : !m.frozen();
  }

  static size_t tasks(const Model& m) {
    return m.geometry().partials();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Geometry g = data.model.geometry();
    Inputs inputs = Inputs::read(data);
    Block<Adjoint> block(data, g, inputs);
    for (size_t task = range.begin; task < range.end; ++task) {
      Status status = block.run(task);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// With no centering the partial means remain zero and the same
/// reduction computes an uncentered second moment or dot product.
class Merge {
public:
  Merge(const Data& data, const Geometry& shape)
      : shape_(shape), partials_(data.temporary(Partials)), stride_(data.model.partial_words()) {}

  template <bool Adjoint>
  Status combine(size_t key, Record& record, Projection& projection) const {
    if (key >= shape_.records || !shape_.partitions) {
      return Status::invalid_argument;
    }
    double count = 0;
    Total numerator;
    size_t start = key * shape_.partitions;
    size_t end = start + shape_.partitions;
    for (size_t i = start; i < end; ++i) {
      Partial p;
      Status status = Partial::load(partials_, stride_, i, shape_.extent, p);
      if (status != Status::ok) {
        return status;
      }
      count += p.count;
      numerator.merge(scale(Adjoint ? p.gradient : p.mean, p.count));
    }
    if (count > shape_.extent || (Adjoint && record.count != count)) {
      return Status::malformed;
    }
    Total mean = divide(numerator, count);
    if constexpr (!Adjoint) {
      record.count = count;
      record.mean = mean;
    }

    Total sum;
    for (size_t i = start; i < end; ++i) {
      Partial p;
      Status status = Partial::load(partials_, stride_, i, shape_.extent, p);
      if (status != Status::ok) {
        return status;
      }
      if (!p.count) {
        continue;
      }
      sum.merge(p.centered);
      Total dx = subtract(p.mean, record.mean);
      Total dy = Adjoint ? subtract(p.gradient, mean) : dx;
      sum.merge(scale(product(dx, dy), p.count));
    }
    if constexpr (Adjoint) {
      projection.mean = mean;
      projection.covariance = divide(sum, count);
    } else {
      record.variance = divide(sum, count);
    }
    return Status::ok;
  }

private:
  const Geometry& shape_;
  Span<double> partials_;
  size_t stride_;
};

} // namespace aigpu::dnn::channel_norm::detail

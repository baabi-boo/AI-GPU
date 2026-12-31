// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "incidence.hpp"

namespace aigpu::dnn::triplet {

namespace detail {

using contrast::detail::Normalization;
using contrast::detail::Sums;

struct Edges {
  Tuple tuple;
  Vector point[3];
  double multiplier = 0;

  Status load(const Data& data, const Geometry& geometry, size_t item) {
    auto status = Tuple::load(data, item, tuple);
    if (status != Status::ok || !tuple.present()) {
      return status;
    }
    multiplier = seed(data, item) * tuple.slope;
    for (size_t j = 0; j < 3; ++j) {
      status = geometry.vector(tuple.rows[j], point[j]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status contribute(const Geometry& geometry, size_t row, size_t n, Sums result) const {
    if (!tuple.present()) {
      return Status::malformed;
    }
    int positive = int(row == tuple.rows[0]) - int(row == tuple.rows[1]);
    int negative = int(row == tuple.rows[tuple.swap]) - int(row == tuple.rows[2]);
    if (!positive && !negative) {
      return Status::malformed;
    }
    for (size_t d = 0; d < n; ++d) {
      Total sum;
      if (positive) {
        auto delta = difference(point[0][d], point[1][d]);
        sum = scaled(geometry.sensitivity(delta, d, tuple.positive), positive);
      }
      if (negative) {
        auto delta = difference(point[tuple.swap][d], point[2][d]);
        sum.merge(scaled(geometry.sensitivity(delta, d, tuple.negative), -negative));
      }
      result.merge(d, scaled(sum, multiplier));
    }
    return Status::ok;
  }

  Total metric(const Geometry& geometry, size_t d) const {
    if (!tuple.present() || !multiplier) {
      return {};
    }
    auto pos = difference(point[0][d], point[1][d]);
    auto neg = difference(point[tuple.swap][d], point[2][d]);
    auto a = geometry.metric_gradient(pos, tuple.positive);
    auto b = geometry.metric_gradient(neg, tuple.negative);
    return scaled(difference(a, b), multiplier);
  }
};

struct Reverse {
  static bool required(const Model& model) {
    return model.wants(AIGPU_TRIPLET_D_INPUT | AIGPU_TRIPLET_D_METRIC);
  }

  static size_t tasks(const Model& model) {
    size_t embeddings = model.wants(AIGPU_TRIPLET_D_INPUT) ? model.config.rows : 0;
    return embeddings + model.count(DMetric);
  }

  static size_t elements(const Model& model) {
    return model.count(DInput) + model.count(DMetric);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Geometry geometry(data);
    auto index = Adjacency::from(data);
    size_t parameters = data.model.count(DMetric);
    for (size_t task = range.begin; task < range.end; ++task) {
      auto status = task < parameters
                  ? metric(data, geometry, task, metrics)
                  : input(data, geometry, index, task-parameters, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status metric(const Data& data, const Geometry& geometry, size_t d, Metrics& metrics) {
    Total total;
    for (size_t i = 0; i < data.model.config.items; ++i) {
      Edges edges;
      auto status = edges.load(data, geometry, i);
      if (status != Status::ok) {
        return status;
      }
      total.merge(edges.metric(geometry, d));
    }
    return data.write(DMetric, d, total.value(), metrics);
  }

  static Status input(const Data& data, const Geometry& geometry, const Adjacency& index,
                      size_t row, Metrics& metrics) {
    const auto& c = data.model.config;
    Interval range;
    auto status = index.range(row, range);
    if (status != Status::ok) {
      return status;
    }
    size_t start = row*c.features;
    Sums totals{data.temporary(Components).data + 2*start};
    totals.clear(c.features);
    for (size_t j = range.begin; j < range.end; ++j) {
      double item = index.items[j];
      if (!(item >= 0 && item < c.items) || size_t(item) != item) {
        return Status::malformed;
      }
      Edges edges;
      status = edges.load(data, geometry, size_t(item));
      if (status == Status::ok) {
        status = edges.contribute(geometry, row, c.features, totals);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    Vector x;
    Normalization norm;
    if (c.epsilon) {
      status = geometry.vector(row, x);
      if (status != Status::ok) {
        return status;
      }
      norm.project(x, totals, c.features);
    }
    for (size_t d = 0; d < c.features; ++d) {
      auto g = totals.get(d);
      double value = c.epsilon ? norm.transpose(x, d, g, c.epsilon) : g.value();
      status = data.write(DInput, start+d, value, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace detail

using Prepare = batch::Pass<Model, detail::Prepare>;
using Select = batch::Pass<Model, detail::Select>;
using Objective = batch::Pass<Model, detail::Objective>;
using Reverse = batch::Pass<Model, detail::Reverse>;

} // namespace aigpu::dnn::triplet

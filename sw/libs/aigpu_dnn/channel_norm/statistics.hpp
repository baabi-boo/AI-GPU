// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "partitions.hpp"

namespace aigpu::dnn::channel_norm::detail {

struct StatisticsPass {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.geometry().records;
  }

  static size_t elements(const Model& m) {
    return m.count(Model::SavedMean) + m.count(Model::SavedInverse);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& m = data.model;
    Geometry g = m.geometry();
    Merge merge(data, g);
    Inputs inputs = Inputs::read(data);
    auto records = data.temporary(Statistics);
    for (size_t key = range.begin; key < range.end; ++key) {
      Record record;
      Projection unused;
      Status status = g.frozen ? frozen(data, g, inputs, key, record)
                               : merge.combine<false>(key, record, unused);
      if (status != Status::ok) {
        return status;
      }
      if (m.update() && record.count == 1) {
        // The unbiased variance of a singleton is undefined.
        return Status::invalid_shape;
      }
      if (record.count) {
        record.inverse = 1 / sqrt(record.variance.value() + m.config.epsilon);
      }
      status = record.save(records, key, g.extent);
      if (status == Status::ok && m.flag(AIGPU_CHANNEL_SAVE)) {
        status = data.write(Model::SavedMean, key, record.mean.value(), metrics);
        if (status == Status::ok) {
          status = data.write(Model::SavedInverse, key, record.inverse, metrics);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  static Status frozen(const Data& data, const Geometry& g, const Inputs& inputs,
                       size_t key, Record& result) {
    double variance = inputs.variance[key];
    if (variance < 0) {
      return Status::invalid_argument;
    }
    if (data.model.flag(AIGPU_CHANNEL_ENABLED)) {
      for (size_t i = 0; i < g.extent; ++i) {
        bool active;
        Status status = data.enabled(Model::Enabled, g.point(g.observation(key, i)), active);
        if (status != Status::ok) {
          return status;
        }
        result.count += active;
      }
    } else {
      result.count = static_cast<double>(g.extent);
    }
    if (result.count) {
      result.mean.high = inputs.mean[key];
      result.variance.high = variance;
    }
    return Status::ok;
  }
};

struct ProjectionPass {
  static bool required(const Model& m) {
    return m.project();
  }

  static size_t tasks(const Model& m) {
    return m.geometry().records;
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Geometry g = data.model.geometry();
    auto statistics = data.temporary(Statistics);
    auto projections = data.temporary(Projections);
    Merge merge(data, g);
    for (size_t key = range.begin; key < range.end; ++key) {
      Record record;
      Projection projection;
      Status status = Record::load(statistics, key, g.extent, record);
      if (status == Status::ok) {
        status = merge.combine<true>(key, record, projection);
      }
      if (status == Status::ok) {
        status = projection.save(projections, key);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::channel_norm::detail

namespace aigpu::dnn::channel_norm {

using Moments = batch::Pass<Model, detail::Partition<false>>;
using Resolve = batch::Pass<Model, detail::StatisticsPass>;
using Covariance = batch::Pass<Model, detail::Partition<true>>;
using ResolveCovariance = batch::Pass<Model, detail::ProjectionPass>;

} // namespace aigpu::dnn::channel_norm

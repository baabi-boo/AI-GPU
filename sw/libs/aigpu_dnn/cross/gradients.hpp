// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "transpose.hpp"

namespace aigpu::dnn::cross::detail {

/// K and V have one shared source. Accumulate both paths before
/// applying a single RMS transpose. Saving their joint gradient is
/// only needed when a later pass reduces the gain across tokens.
struct SourceGradient {
  Projected first;
  Projected value;
  Span<double> saved;
  bool query;

  static SourceGradient bind(const Data& data, const Geometry& g, bool query) {
    return {Projected::bind(data, g, query ? Projection::query : Projection::key),
            Projected::bind(data, g, Projection::value), data.temporary(query ? XSlope : MemorySlope),
            query};
  }

  double raw(size_t token, size_t column) const {
    Total sum;
    first.transpose(token, column, sum);
    if (!query) {
      value.transpose(token, column, sum);
    }
    return sum.value();
  }

  Status row(const Data& data, size_t token, Metrics& metrics) const {
    const auto& x = first.input;
    size_t base = token * x.width;
    if (saved.data) {
      for (size_t i = 0; i < x.width; ++i) {
        double value = raw(token, i);
        if (!__builtin_isfinite(value)) {
          return Status::overflow;
        }
        saved[base + i] = value;
      }
    }
    if (!data.model.wants(first.bank.source)) {
      return Status::ok;
    }
    auto source = [&](size_t i, double& result) {
      result = x.x[base + i];
      return Status::ok;
    };
    auto gradient = [&](size_t i, double& result) {
      double input = saved.data ? saved[base + i] : raw(token, i);
      result = input * x.scale(i);
      return __builtin_isfinite(result) ? Status::ok : Status::overflow;
    };
    qkv::Normal norm;
    qkv::Delta delta;
    if (x.records.data) {
      Status status = x.statistics(token, norm);
      if (status == Status::ok) {
        status = qkv::Delta::compute(x.geometry(), {}, norm, source, gradient, delta);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    size_t slot = Model::derivative(first.bank.source);
    for (size_t i = 0; i < x.width; ++i) {
      double upstream;
      Status status = gradient(i, upstream);
      if (status != Status::ok) {
        return status;
      }
      double dx = x.records.data ? delta.apply(norm, x.x[base + i], upstream) : upstream;
      status = data.write(slot, base + i, dx, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Each weight and bias is reduced in token order. Head parameters
/// instead consume the per-query partials from the attention transpose.
struct Parameters {
  static constexpr size_t operands[] = {
      AIGPU_CROSS_WQ, AIGPU_CROSS_WK, AIGPU_CROSS_WV,
      AIGPU_CROSS_BQ, AIGPU_CROSS_BK, AIGPU_CROSS_BV,
      AIGPU_CROSS_HEAD_SCALE, AIGPU_CROSS_SLOPE};

  static size_t count(const Model& model, const Geometry& g) {
    size_t n = 0;
    for (size_t operand : operands) {
      n += model.gradients_for(operand, g);
    }
    return n;
  }

  static double head(const Data& data, const Geometry& g, size_t operand, size_t index) {
    Pairs partials{data.temporary(HeadSlope)};
    size_t offset = operand == AIGPU_CROSS_SLOPE ? 1 : 0;
    Total sum;
    for (size_t t = 0; t < g.q.tokens; ++t) {
      sum.merge(partials.get(2 * g.q.row(t, index) + offset));
    }
    return sum.value();
  }

  static Status write(const Data& data, const Geometry& g, size_t index, Metrics& metrics) {
    for (size_t operand : operands) {
      size_t count = data.model.gradients_for(operand, g);
      if (index < count) {
        double value;
        if (operand == AIGPU_CROSS_HEAD_SCALE || operand == AIGPU_CROSS_SLOPE) {
          value = head(data, g, operand, index);
        } else {
          bool bias = operand >= AIGPU_CROSS_BQ;
          auto bank = Projection(operand - (bias ? AIGPU_CROSS_BQ : AIGPU_CROSS_WQ));
          auto source = Projected::bind(data, g, bank);
          value = source.parameter(bias, index);
        }
        return data.write(Model::derivative(operand), index, value, metrics);
      }
      index -= count;
    }
    return Status::wrong_order;
  }
};

struct DenseTranspose {
  static bool required(const Model& m) {
    return m.attention();
  }

  static size_t tasks(const Model& m) {
    auto g = m.geometry();
    return (m.source_slope(true) ? g.q.tokens : 0) + (m.source_slope(false) ? g.k.tokens : 0)
         + Parameters::count(m, g);
  }

  static size_t elements(const Model& m) {
    auto g = m.geometry();
    return m.gradients_for(AIGPU_CROSS_X, g) + m.gradients_for(AIGPU_CROSS_MEMORY, g)
         + Parameters::count(m, g);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Geometry g = data.model.geometry();
    size_t queries = data.model.source_slope(true) ? g.q.tokens : 0;
    size_t inputs = queries + (data.model.source_slope(false) ? g.k.tokens : 0);
    for (size_t i = range.begin; i < range.end; ++i) {
      Status status;
      if (i < inputs) {
        bool query = i < queries;
        auto op = SourceGradient::bind(data, g, query);
        status = op.row(data, query ? i : i - queries, metrics);
      } else {
        status = Parameters::write(data, g, i - inputs, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Gains {
  static bool required(const Model& m) {
    return m.wants(AIGPU_CROSS_X_GAIN) || m.wants(AIGPU_CROSS_MEMORY_GAIN);
  }

  static size_t tasks(const Model& m) {
    auto g = m.geometry();
    return m.gradients_for(g.q.gain, g) + m.gradients_for(g.k.gain, g);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Geometry g = data.model.geometry();
    size_t split = data.model.gradients_for(g.q.gain, g);
    for (size_t i = range.begin; i < range.end; ++i) {
      bool query = i < split;
      const auto& bank = query ? g.q : g.k;
      auto x = Input::bind(data, query);
      auto dy = data.temporary(query ? XSlope : MemorySlope);
      size_t column = query ? i : i - split;
      Total sum;
      for (size_t t = 0; t < bank.tokens; ++t) {
        ffn::multiply(sum, dy[t * bank.input + column], x.base(t, column));
      }
      Status status = data.write(Model::derivative(bank.gain), column, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::cross::detail

namespace aigpu::dnn::cross {

using Encode = batch::Pass<Model, detail::Encode>;
using Attend = batch::Pass<Model, detail::Attend>;
using Finish = batch::Pass<Model, detail::Finish>;
using OutputParameters = batch::Pass<Model, detail::OutputParameters>;
using Seed = batch::Pass<Model, detail::Seed>;
using Edges = batch::Pass<Model, detail::Edges>;
using DenseTranspose = batch::Pass<Model, detail::DenseTranspose>;
using Gains = batch::Pass<Model, detail::Gains>;

} // namespace aigpu::dnn::cross

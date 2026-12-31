// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "position.hpp"
#include "projection.hpp"

namespace aigpu::dnn::qkv {

/// Each task owns one token/head pair. Forward owns the mapped Q/K/V
/// rows. Reverse owns a disjoint interval of the original packed row.
struct alignas(8) HeadPass {
  Storage data;
  uint32_t reverse = 0;
  uint32_t reserved = 0;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    const auto& g = data.geometry;
    if (reverse && !g.wants(AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL)) {
      return g.records();
    }
    return g.tasks();
  }

  size_t elements() const {
    const auto& g = data.geometry;
    if (!reverse) {
      return g.input_cells();
    }
    return count(g, DInput) + count(g, DResidual);
  }

  Status check() const {
    if (reserved || reverse > 1 || (reverse && !data.geometry.has_pullback())) {
      return Status::invalid_argument;
    }
    return data.check();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok) {
      return status;
    }
    const auto& g = data.geometry;
    for (size_t task = interval.begin; task < interval.end; ++task) {
      size_t index = task;
      if (reverse && !g.wants(AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL)) {
        size_t heads = size_t(g.config.heads) + g.config.kv_heads;
        index += task / heads * g.config.kv_heads;
      }
      Head row;
      status = g.head(index, row);
      if (status != Status::ok) {
        return status;
      }
      Projection projection(data, row);
      status = projection.open();
      if (status == Status::ok) {
        status = reverse ? projection.backward(metrics) : projection.forward(metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Packed channel order may differ from both the activation order
/// and the sharing order for Q/K affine parameters.
struct alignas(8) BiasGradient {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return data.geometry.channels();
  }

  size_t elements() const {
    return tasks();
  }

  Status check() const {
    return data.geometry.wants(AIGPU_QKV_D_BIAS) ? data.check() : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok) {
      return status;
    }
    for (size_t col = interval.begin; col < interval.end; ++col) {
      Feature feature;
      status = data.geometry.feature(col, feature);
      if (status != Status::ok) {
        return status;
      }
      Total total;
      for (size_t t = 0; t < data.geometry.tokens(); ++t) {
        feature.row.token = t;
        Projection projection(data, feature.row);
        status = projection.open();
        if (status == Status::ok) {
          status = projection.packed_bias(feature.column, total);
        }
        if (status != Status::ok) {
          return status;
        }
      }
      status = data.write(DBias, col, total.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Each affine feature is reduced in flattened token, then head order.
/// A missing gain or bias derivative costs no output or reduction pass.
struct alignas(8) AffineGradient {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return parameters(Stream::query) + parameters(Stream::key);
  }

  size_t elements() const {
    const auto& g = data.geometry;
    return count(g, DQGain) + count(g, DKGain) + count(g, DQBias) + count(g, DKBias);
  }

  Status check() const {
    Status status = data.check();
    if (status != Status::ok) {
      return status;
    }
    return tasks() ? Status::ok : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok) {
      return status;
    }
    size_t first_key = parameters(Stream::query);
    for (size_t task = interval.begin; task < interval.end; ++task) {
      bool query = task < first_key;
      status = reduce(query ? Stream::query : Stream::key, query ? task : task - first_key, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  size_t parameters(Stream stream) const {
    return data.geometry.has_affine_gradient(stream) ? data.geometry.affine_count(stream) : 0;
  }

  Status reduce(Stream stream, size_t parameter, Metrics& metrics) const {
    const auto& g = data.geometry;
    Slot dg = stream == Stream::query ? DQGain : DKGain;
    Slot db = stream == Stream::query ? DQBias : DKBias;
    bool need_gain = !data.planes[dg].absent();
    size_t col = parameter % g.config.width;
    size_t begin = parameter / g.config.width;
    size_t stop = g.has(AIGPU_QKV_PER_HEAD) ? begin + 1 : g.heads(stream);
    Total gain;
    Total bias;
    for (size_t t = 0; t < g.tokens(); ++t) {
      for (size_t h = begin; h < stop; ++h) {
        Head row{static_cast<uint32_t>(t), static_cast<uint32_t>(h), stream};
        Projection projection(data, row);
        Status status = projection.open();
        if (status == Status::ok) {
          status = projection.parameters(col, need_gain, gain, bias);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    Status status = Status::ok;
    if (need_gain) {
      status = data.write(dg, parameter, gain.value(), metrics);
    }
    if (status == Status::ok && !data.planes[db].absent()) {
      status = data.write(db, parameter, bias.value(), metrics);
    }
    return status;
  }
};

/// One task owns each cosine/sine pair, including unreferenced pairs.
/// The position index avoids scanning all tokens for every window row.
struct alignas(8) RotaryGradient {
  Storage data;

  bool overlaps(Region region) const {
    return data.overlaps(region);
  }

  size_t tasks() const {
    return elements() / 2;
  }

  size_t elements() const {
    return data.geometry.rotor_cells();
  }

  Status check() const {
    return data.geometry.wants(AIGPU_QKV_D_ROTARY) ? data.check() : Status::wrong_order;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval interval;
    Status status = kernels::partition(tasks(), workers, worker, interval);
    if (status != Status::ok || interval.begin == interval.end) {
      return status;
    }
    PositionIndex index;
    status = PositionIndex::open(data, index);
    if (status != Status::ok) {
      return status;
    }
    const auto& g = data.geometry;
    bool split = g.config.pairing == AIGPU_ATTN_ROTARY_SPLIT_HALF;
    size_t pairs = g.config.rotary_features / 2;
    for (size_t task = interval.begin; task < interval.end; ++task) {
      size_t pair = task % pairs;
      size_t low = g.config.first_feature + (split ? pair : 2 * pair);
      size_t high = low + (split ? pairs : 1);
      Total dc;
      Total ds;
      status = index.visit(task / pairs, [&](uint32_t token) {
        for (size_t i = 0; i < size_t(g.config.heads) + g.config.kv_heads; ++i) {
          Head row;
          Status status = g.head(size_t(token) * g.head_count() + i, row);
          if (status != Status::ok) {
            return status;
          }
          Projection projection(data, row);
          status = projection.open();
          if (status == Status::ok) {
            status = projection.coefficients(low, high, dc, ds);
          }
          if (status != Status::ok) {
            return status;
          }
        }
        return Status::ok;
      });
      if (status == Status::ok) {
        status = data.write(DRotary, 2 * task, dc.value(), metrics);
      }
      if (status == Status::ok) {
        status = data.write(DRotary, 2 * task + 1, ds.value(), metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

static_assert(sizeof(HeadPass) == 528 && sizeof(BiasGradient) == 520);
static_assert(sizeof(AffineGradient) == 520 && sizeof(RotaryGradient) == 520);

} // namespace aigpu::dnn::qkv

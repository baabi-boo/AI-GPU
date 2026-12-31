// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"

namespace aigpu::dnn::deform::detail {

struct Field {
  size_t partition;
  size_t site;
  size_t tap;
};

/// Position and modulation logits share the same outer indexing.
/// A partition belongs to one field batch and one offset group.
/// The component axis precedes the output sites for contiguous DMA.
struct Fields {
  Grid grid;
  size_t groups;
  size_t channels;
  bool shared;
  double scale;
  Span<const float> displacement;
  Span<double> table;

  static Fields bind(const Data& data) {
    const auto& m = data.model;
    const auto& c = m.config;
    return {m.geometry(), c.offset_groups, c.input / c.offset_groups, m.shared(),
            c.offset_scale, data.source(Model::source(AIGPU_DEFORM_OFFSET)),
            data.temporary(Stencils)};
  }

  size_t partition(size_t batch, size_t input) const {
    return (shared ? 0 : batch * groups) + input / channels;
  }

  Interval batches_for(size_t partition, size_t batches) const {
    size_t first = partition / groups;
    return shared ? Interval{0, batches} : Interval{first, first + 1};
  }

  Interval inputs_for(size_t partition) const {
    size_t first = partition % groups * channels;
    return {first, first + channels};
  }

  size_t row(Field field) const {
    return field.partition * grid.right + field.site;
  }

  size_t index(Field field) const {
    return (field.partition * grid.taps + field.tap) * grid.right + field.site;
  }

  size_t component(Field field, size_t axis) const {
    size_t base = field.partition * grid.taps + field.tap;
    return (base * grid.rank + axis) * grid.right + field.site;
  }

  Field decode(size_t index) const {
    return {index / grid.right / grid.taps, index % grid.right, index / grid.right % grid.taps};
  }

  Status cache(Field field) const {
    spatial::LinearPair pairs[spatial::dimensions];
    Status status = generate(field, pairs);
    if (status != Status::ok) {
      return status;
    }
    for (size_t d = 0; d < grid.rank; ++d) {
      status = pairs[d].save(table, component(field, d));
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  Status footprint(Field field, spatial::Linear& result) const {
    spatial::LinearPair pairs[spatial::dimensions];
    if (table.data) {
      for (size_t d = 0; d < grid.rank; ++d) {
        Status status = spatial::LinearPair::load(table, component(field, d),
                                                  grid.axes[d].left, pairs[d]);
        if (status != Status::ok) {
          return status;
        }
      }
    } else {
      Status status = generate(field, pairs);
      if (status != Status::ok) {
        return status;
      }
    }
    return result.compose(pairs, grid.rank);
  }

private:
  Status generate(Field field, spatial::LinearPair (&pairs)[spatial::dimensions]) const {
    auto position = grid.decompose(field.site, false);
    auto kernel = grid.kernel(field.tap);
    for (size_t d = 0; d < grid.rank; ++d) {
      const auto& axis = grid.axes[d];
      int64_t padded = int64_t(position.x[d]) * axis.stride + int64_t(kernel.x[d]) * axis.dilation;
      int64_t origin = padded - int64_t(axis.before);
      size_t index = component(field, d);
      if (!displacement.data || index >= displacement.size) {
        return Status::insufficient_storage;
      }
      double shift = scale * displacement[index];
      Status status = spatial::LinearPair::shift(origin, shift, axis.left, axis.boundary, pairs[d]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Modulator {
  uint32_t kind;
  Span<const float> scores;
  Span<double> rows;

  static Modulator bind(const Data& data) {
    return {data.model.config.modulation, data.source(Model::source(AIGPU_DEFORM_MODULATION)),
            data.temporary(Normalizers)};
  }

  /// Each softmax row retains its own reference score and denominator.
  /// Keeping them separate avoids rounding a small log partition into
  /// a large shift for equal logits.
  Status normalize(const Fields& fields, Field field) const {
    size_t row = fields.row(field);
    if (!rows.data || row >= rows.size / 2 || !scores.data) {
      return Status::insufficient_storage;
    }
    double peak = 0;
    for (field.tap = 0; field.tap < fields.grid.taps; ++field.tap) {
      double v = scores[fields.index(field)];
      if (!field.tap || v > peak) {
        peak = v;
      }
    }
    Total mass;
    for (field.tap = 0; field.tap < fields.grid.taps; ++field.tap) {
      mass.add(exp(scores[fields.index(field)] - peak));
    }
    if (!mass.valid() || mass.value() < 1) {
      return Status::nonfinite;
    }
    rows[2 * row] = peak;
    rows[2 * row + 1] = mass.value();
    return Status::ok;
  }

  double value(const Fields& fields, Field field) const {
    if (!scores.data) {
      return 1;
    }
    double score = scores[fields.index(field)];
    if (kind == AIGPU_DEFORM_SOFTMAX) {
      size_t row = fields.row(field);
      return exp(score - rows[2 * row]) / rows[2 * row + 1];
    }
    if (kind == AIGPU_DEFORM_SIGMOID) {
      return ffn::Logistic::evaluate(score).high;
    }
    return score;
  }

  double element_slope(size_t index) const {
    if (kind == AIGPU_DEFORM_SIGMOID) {
      ffn::Logistic pair = ffn::Logistic::evaluate(scores[index]);
      return pair.low * pair.high;
    }
    return 1;
  }
};

struct Prepare {
  static bool required(const Model& m) {
    return m.indexed() || m.normalized();
  }

  static size_t tasks(const Model& m) {
    return m.rows();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Fields fields = Fields::bind(data);
    Modulator masks = Modulator::bind(data);
    for (size_t row = range.begin; row < range.end; ++row) {
      Field field{row / fields.grid.right, row % fields.grid.right, 0};
      if (data.model.normalized()) {
        Status status = masks.normalize(fields, field);
        if (status != Status::ok) {
          return status;
        }
      }
      if (data.model.indexed()) {
        for (; field.tap < fields.grid.taps; ++field.tap) {
          Status status = fields.cache(field);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::deform::detail

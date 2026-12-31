// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "columns.hpp"

namespace aigpu::dnn::deform::detail {

struct Images {
  static bool required(const Model& m) {
    return m.wants(AIGPU_DEFORM_X);
  }

  static size_t tasks(const Model& m) {
    return size_t(m.config.batches) * m.config.input;
  }

  static size_t elements(const Model& m) {
    return m.operand_count(AIGPU_DEFORM_X);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Columns matrix = Columns::bind(data);
    spatial::Accumulator accumulator;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t batch = i / matrix.x.channels;
      size_t input = i % matrix.x.channels;
      Status status = accumulator.clear(data.temporary(Scatter), i, matrix.x.spatial);
      if (status != Status::ok) {
        return status;
      }
      status = reduce(data, matrix, batch, input, accumulator);
      if (status != Status::ok) {
        return status;
      }
      for (size_t site = 0; site < matrix.x.spatial; ++site) {
        size_t index = matrix.x.offset(batch, input, site);
        double value;
        status = accumulator.read(site, value);
        if (status == Status::ok) {
          status = data.write(Model::derivative(AIGPU_DEFORM_X), index, value, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  static Status reduce(const Data& data, const Columns& matrix, size_t batch,
                       size_t input, spatial::Accumulator& accumulator) {
    size_t partition = matrix.fields.partition(batch, input);
    for (size_t site = 0; site < matrix.y.spatial; ++site) {
      bool active;
      Status status = data.enabled(Model::Enabled, batch * matrix.y.spatial + site, active);
      if (status != Status::ok) {
        return status;
      }
      if (!active) {
        continue;
      }
      for (size_t tap = 0; tap < matrix.filter.taps; ++tap) {
        Field field{partition, site, tap};
        double modulation = matrix.masks.value(matrix.fields, field);
        double seed = matrix.adjoint(batch, input, site, tap);
        if (seed && modulation) {
          spatial::Linear stencil;
          status = matrix.fields.footprint(field, stencil);
          if (status == Status::ok) {
            status = stencil.scatter(accumulator, seed * modulation);
          }
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }
};

/// A single offset group can cross several convolution group
/// boundaries. Accumulate through the actual input-channel range,
/// selecting a distinct local filter transpose for each channel.
struct FieldSlope {
  Total displacement[spatial::dimensions];
  Total modulation;

  Status reduce(const Data& data, const Columns& matrix, Field field) {
    const auto& m = data.model;
    const auto& fields = matrix.fields;
    spatial::Linear stencil;
    Status status = fields.footprint(field, stencil);
    if (status != Status::ok) {
      return status;
    }
    auto batches = fields.batches_for(field.partition, m.config.batches);
    auto inputs = fields.inputs_for(field.partition);
    bool need_slope = m.wants(AIGPU_DEFORM_OFFSET);
    for (size_t b = batches.begin; b < batches.end; ++b) {
      bool active;
      status = data.enabled(Model::Enabled, b * fields.grid.right + field.site, active);
      if (status != Status::ok) {
        return status;
      }
      if (!active) {
        continue;
      }
      for (size_t i = inputs.begin; i < inputs.end; ++i) {
        double seed = matrix.adjoint(b, i, field.site, field.tap);
        spatial::Interpolation x;
        status = stencil.gather(matrix.image, matrix.x, b, i, need_slope, x);
        if (status != Status::ok) {
          return status;
        }
        if (m.wants(AIGPU_DEFORM_MODULATION)) {
          ffn::multiply(modulation, x.sample, seed);
        }
        if (need_slope) {
          for (size_t d = 0; d < fields.grid.rank; ++d) {
            ffn::multiply(displacement[d], x.slope[d], seed);
          }
        }
      }
    }
    return Status::ok;
  }

  Status publish(const Data& data, const Columns& matrix, Field field, Metrics& metrics) const {
    const auto& fields = matrix.fields;
    if (data.model.wants(AIGPU_DEFORM_OFFSET)) {
      double factor = matrix.masks.value(fields, field) * fields.scale;
      size_t slot = Model::derivative(AIGPU_DEFORM_OFFSET);
      for (size_t d = 0; d < fields.grid.rank; ++d) {
        size_t i = fields.component(field, d);
        Status status = data.write(slot, i, displacement[d].value() * factor, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    if (data.model.wants(AIGPU_DEFORM_MODULATION)) {
      size_t index = fields.index(field);
      if (data.model.normalized()) {
        data.temporary(ModulationSlope)[index] = modulation.value();
      } else {
        size_t slot = Model::derivative(AIGPU_DEFORM_MODULATION);
        double derivative = modulation.value() * matrix.masks.element_slope(index);
        return data.write(slot, index, derivative, metrics);
      }
    }
    return Status::ok;
  }
};

struct Parameters {
  static bool required(const Model& m) {
    return m.parameters();
  }

  static size_t tasks(const Model& m) {
    return m.samples();
  }

  static size_t elements(const Model& m) {
    size_t offsets = m.count(Model::derivative(AIGPU_DEFORM_OFFSET));
    return offsets + (m.normalized() ? 0 : m.count(Model::derivative(AIGPU_DEFORM_MODULATION)));
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Columns matrix = Columns::bind(data);
    for (size_t i = range.begin; i < range.end; ++i) {
      Field field = matrix.fields.decode(i);
      FieldSlope slope;
      Status status = slope.reduce(data, matrix, field);
      if (status == Status::ok) {
        status = slope.publish(data, matrix, field, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

/// Differentiate the tap softmax as an unnormalized weighted sum
/// followed by a single division. The peak term need never be
/// subtracted from a rounded probability of one.
struct Projection {
  static bool required(const Model& m) {
    return m.normalized() && m.wants(AIGPU_DEFORM_MODULATION);
  }

  static size_t tasks(const Model& m) {
    return m.rows();
  }

  static size_t elements(const Model& m) {
    return m.samples();
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Fields fields = Fields::bind(data);
    Modulator masks = Modulator::bind(data);
    auto slopes = data.temporary(ModulationSlope);
    size_t taps = fields.grid.taps;
    for (size_t row = range.begin; row < range.end; ++row) {
      double maximum = masks.rows[2 * row];
      double mass = masks.rows[2 * row + 1];
      Field field{row / fields.grid.right, row % fields.grid.right, 0};
      Total denominator;
      Total weighted;
      for (field.tap = 0; field.tap < taps; ++field.tap) {
        size_t i = fields.index(field);
        double term = exp(masks.scores[i] - maximum);
        denominator.add(term);
        ffn::multiply(weighted, term, slopes[i]);
      }
      for (field.tap = 0; field.tap < taps; ++field.tap) {
        size_t i = fields.index(field);
        Total residual{-weighted.high, -weighted.low};
        ffn::multiply(residual, denominator.high, slopes[i]);
        ffn::multiply(residual, denominator.low, slopes[i]);
        double gradient = masks.value(fields, field) * (residual.value() / mass);
        Status status = data.write(Model::derivative(AIGPU_DEFORM_MODULATION), i, gradient, metrics);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::deform::detail

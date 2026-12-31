// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "fields.hpp"
#include "../conv/filter.hpp"

namespace aigpu::dnn::deform::detail {

/// The lowered matrix is sampled once per input channel and shared
/// by every output in the convolution group. The adjoint has the same
/// dimensions, so it can replace the samples after the filter pass.
struct Columns {
  Fields fields;
  Modulator masks;
  spatial::Tensor x;
  spatial::Tensor y;
  spatial::Patches patches;
  conv::detail::Filter filter;
  Span<const float> image;
  Span<const float> weights;
  Span<const float> upstream;
  Span<double> cache;

  static Columns bind(const Data& data) {
    const auto& m = data.model;
    const auto& c = m.config;
    bool last = m.flag(AIGPU_DEFORM_CHANNEL_LAST);
    Fields field = Fields::bind(data);
    const auto& g = field.grid;
    return {field, Modulator::bind(data), {c.input, g.left, last}, {c.output, g.right, last},
            {c.input, g.right, g.taps, true}, {m.per_group(), c.output / c.groups, g.taps, false},
            data.source(Model::source(AIGPU_DEFORM_X)),
            data.source(Model::source(AIGPU_DEFORM_FILTER)),
            data.source(Model::Upstream), data.temporary(Lowered)};
  }

  Status sample(size_t batch, size_t input, size_t site, size_t tap, double& result) const {
    Field field{fields.partition(batch, input), site, tap};
    spatial::Linear stencil;
    Status status = fields.footprint(field, stencil);
    if (status != Status::ok) {
      return status;
    }
    spatial::Interpolation xval;
    status = stencil.gather(image, x, batch, input, false, xval);
    if (status == Status::ok) {
      result = masks.value(fields, field) * xval.sample;
    }
    return status;
  }

  Status get(size_t batch, size_t input, size_t site, size_t tap, double& result) const {
    if (!cache.data) {
      return sample(batch, input, site, tap, result);
    }
    result = cache[patches.offset(batch, input, site, tap)];
    return Status::ok;
  }

  /// A caller has already applied the site mask. The convolution
  /// transpose precedes the interpolation and modulation derivatives.
  double product(size_t batch, size_t input, size_t site, size_t tap) const {
    Interval outputs = filter.outputs(input);
    Total sum;
    for (size_t o = outputs.begin; o < outputs.end; ++o) {
      double seed = upstream[y.offset(batch, o, site)];
      ffn::multiply(sum, seed, weights[filter.offset(input, o, tap)]);
    }
    return sum.value();
  }

  double adjoint(size_t batch, size_t input, size_t site, size_t tap) const {
    return cache.data ? cache[patches.offset(batch, input, site, tap)]
                      : product(batch, input, site, tap);
  }

  Status dot(size_t batch, size_t output, size_t site, Total& sum) const {
    Interval inputs = filter.inputs(output);
    for (size_t tap = 0; tap < filter.taps; ++tap) {
      for (size_t i = inputs.begin; i < inputs.end; ++i) {
        double value;
        Status status = get(batch, i, site, tap, value);
        if (status != Status::ok) {
          return status;
        }
        ffn::multiply(sum, value, weights[filter.offset(i, output, tap)]);
      }
    }
    return Status::ok;
  }
};

template <bool Transpose>
struct Lower {
  static bool required(const Model& m) {
    return m.lowered() && (!Transpose || m.transpose());
  }

  static size_t tasks(const Model& m) {
    return m.count(Lowered);
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    Columns matrix = Columns::bind(data);
    for (size_t index = range.begin; index < range.end; ++index) {
      size_t batch, input, site, tap;
      matrix.patches.decode(index, batch, input, site, tap);
      bool active;
      Status status = data.enabled(Model::Enabled, batch * matrix.y.spatial + site, active);
      if (status != Status::ok) {
        return status;
      }
      double value = 0;
      if (active) {
        if constexpr (Transpose) {
          value = matrix.product(batch, input, site, tap);
        } else {
          status = matrix.sample(batch, input, site, tap, value);
          if (status != Status::ok) {
            return status;
          }
        }
      }
      matrix.cache[index] = value;
    }
    return Status::ok;
  }
};

struct Forward {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::Result);
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Columns matrix = Columns::bind(data);
    auto bias = data.source(Model::source(AIGPU_DEFORM_BIAS));
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t batch, output, site;
      matrix.y.decode(i, batch, output, site);
      bool active;
      Status status = data.enabled(Model::Enabled, batch * matrix.y.spatial + site, active);
      if (status != Status::ok) {
        return status;
      }
      Total sum;
      if (active) {
        status = matrix.dot(batch, output, site, sum);
        if (status != Status::ok) {
          return status;
        }
        if (bias.data) {
          sum.add(bias[output]);
        }
      }
      status = data.write(Model::Result, i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Filters {
  static bool required(const Model& m) {
    return m.wants(AIGPU_DEFORM_FILTER) || m.wants(AIGPU_DEFORM_BIAS);
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_DEFORM_FILTER))
         + m.count(Model::derivative(AIGPU_DEFORM_BIAS));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    Columns matrix = Columns::bind(data);
    size_t weights = data.model.count(Model::derivative(AIGPU_DEFORM_FILTER));
    for (size_t i = range.begin; i < range.end; ++i) {
      bool bias = i >= weights;
      size_t input = 0;
      size_t output = bias ? i - weights : 0;
      size_t tap = 0;
      if (!bias) {
        matrix.filter.decode(i, input, output, tap);
      }
      Total sum;
      for (size_t batch = 0; batch < data.model.config.batches; ++batch) {
        for (size_t site = 0; site < matrix.y.spatial; ++site) {
          bool active;
          Status status = data.enabled(Model::Enabled, batch * matrix.y.spatial + site, active);
          if (status != Status::ok) {
            return status;
          }
          if (active) {
            double sample = 1;
            if (!bias) {
              status = matrix.get(batch, input, site, tap, sample);
              if (status != Status::ok) {
                return status;
              }
            }
            double seed = matrix.upstream[matrix.y.offset(batch, output, site)];
            ffn::multiply(sum, sample, seed);
          }
        }
      }
      size_t slot = Model::derivative(bias ? AIGPU_DEFORM_BIAS : AIGPU_DEFORM_FILTER);
      Status status = data.write(slot, bias ? output : i, sum.value(), metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::deform::detail

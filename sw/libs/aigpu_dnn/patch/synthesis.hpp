// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::patch::detail {

/// One image coordinate owns all its incoming weighted contributions,
/// even if a boundary extension maps several taps to this pixel.
struct Pixel {
  const Data& data;
  const Locations& map;
  Span<const float> source;
  size_t batch;
  size_t channel;
  Total sum;
  Total divisor;

  Status operator()(size_t site, size_t tap) {
    bool active;
    Status status = map.enabled(data, batch, site, active);
    if (status != Status::ok || !active) {
      return status;
    }
    double value = source[map.columns.offset(batch, channel, site, tap)];
    double weight = map.weight(channel, tap);
    ffn::multiply(sum, value, weight);
    if (data.model.config.normalization == AIGPU_PATCH_MEAN) {
      divisor.add(1);
    } else if (data.model.config.normalization == AIGPU_PATCH_ENERGY) {
      divisor.add(weight * weight);
    }
    return Status::ok;
  }

  Status store(size_t index, Metrics& metrics) {
    const auto& m = data.model;
    if (!sum.valid() || !divisor.valid()) {
      return Status::overflow;
    }
    if (m.config.normalization == AIGPU_PATCH_SUM) {
      divisor.high = 1;
    } else {
      divisor.add(m.config.epsilon);
    }
    auto denominator = data.temporary(Divisor);
    if (denominator.data) {
      denominator[index] = divisor.high;
      if (m.energy_gradient()) {
        data.temporary(Tail)[index] = divisor.low;
        data.temporary(Numerator)[index] = sum.high;
        data.temporary(Correction)[index] = sum.low;
      } else {
        denominator[index] = divisor.value();
      }
    }
    double scale = divisor.value();
    double result = scale > 0 ? sum.value() / scale : 0;
    size_t slot = m.fold() ? Model::Result : Model::derivative(AIGPU_PATCH_X);
    return data.write(slot, index, result, metrics);
  }
};

/// Also used for the image gradient of a patch extraction. In that
/// case the source plane is the upstream and no normalization occurs.
struct Synthesis {
  static bool required(const Model& m) {
    return m.sum_to_image();
  }

  static size_t tasks(const Model& m) {
    return m.image_values();
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    const auto& m = data.model;
    auto map = Locations::of(data, walk.grid());
    auto source = data.source(m.fold() ? Model::source(AIGPU_PATCH_X) : Model::Upstream);
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t b, c, site;
      map.image.decode(i, b, c, site);
      Pixel pixel{data, map, source, b, c, {}, {}};
      status = walk.visit(site, true, pixel);
      if (status == Status::ok) {
        status = pixel.store(i, metrics);
      }
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::patch::detail

namespace aigpu::dnn::patch {

using Synthesis = batch::Pass<Model, detail::Synthesis>;

} // namespace aigpu::dnn::patch

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::patch::detail {

struct Ratio {
  Total denominator;
  Total numerator;

  static Ratio read(const Data& data, size_t index) {
    Ratio ratio{};
    auto divisor = data.temporary(Divisor);
    ratio.denominator.high = divisor.data ? divisor[index] : 1;
    if (data.model.energy_gradient()) {
      ratio.denominator.low = data.temporary(Tail)[index];
      ratio.numerator = {data.temporary(Numerator)[index], data.temporary(Correction)[index]};
    }
    return ratio;
  }

  double apply(double image, double weight) const {
    double d = denominator.value();
    return d > 0 ? (image * weight) / d : 0;
  }

  /// The derivative of N/D at this tap is (x*D - 2*w*N)/D^2 for
  /// energy normalization. Subtract before the division, retaining
  /// both components if one observation dominates the overlap.
  Status accumulate(double image, double patch, double weight, bool energy, Total& sum) const {
    double d = denominator.value();
    if (!d) {
      return Status::ok;
    }
    if (!energy) {
      ffn::multiply(sum, image / d, patch);
    } else {
      Total numerator_gradient;
      ffn::multiply(numerator_gradient, patch, denominator.high);
      ffn::multiply(numerator_gradient, patch, denominator.low);
      ffn::multiply(numerator_gradient, -2 * weight, numerator.high);
      ffn::multiply(numerator_gradient, -2 * weight, numerator.low);
      double factor = (image / d) / d;
      ffn::multiply(sum, factor, numerator_gradient.high);
      ffn::multiply(sum, factor, numerator_gradient.low);
    }
    return sum.valid() ? Status::ok : Status::overflow;
  }
};

/// An extraction produces a patch for each site. Its sibling pass for
/// a folded input first applies the inverse overlap divisor to the
/// upstream image, then performs the same weighted sampling.
struct Analysis {
  static bool required(const Model& m) {
    return m.extract();
  }

  static size_t tasks(const Model& m) {
    return m.column_values();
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
    auto input = data.source(m.fold() ? Model::Upstream : Model::source(AIGPU_PATCH_X));
    size_t slot = m.fold() ? Model::derivative(AIGPU_PATCH_X) : Model::Result;
    for (size_t i = range.begin; i < range.end; ++i) {
      size_t b, c, site, tap;
      map.columns.decode(i, b, c, site, tap);
      bool active;
      status = map.enabled(data, b, site, active);
      if (status != Status::ok) {
        return status;
      }
      double result = 0;
      if (active) {
        size_t pixel;
        status = walk.source(site, tap, pixel);
        if (status != Status::ok) {
          return status;
        }
        if (pixel != map.image.spatial) {
          size_t j = map.image.offset(b, c, pixel);
          result = Ratio::read(data, j).apply(input[j], map.weight(c, tap));
        }
      }
      status = data.write(slot, i, result, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

struct Weight {
  static bool required(const Model& m) {
    return m.wants(AIGPU_PATCH_WEIGHT);
  }

  static size_t tasks(const Model& m) {
    return m.count(Model::derivative(AIGPU_PATCH_WEIGHT));
  }

  static size_t elements(const Model& m) {
    return tasks(m);
  }

  static Status coefficient(const Data& data, const spatial::Walk& walk, const Locations& map,
                            size_t i, Total& sum) {
    const auto& m = data.model;
    auto image = data.source(m.fold() ? Model::Upstream : Model::source(AIGPU_PATCH_X));
    auto patches = data.source(m.fold() ? Model::source(AIGPU_PATCH_X) : Model::Upstream);
    size_t tap = i % map.columns.taps;
    size_t first = i / map.columns.taps;
    size_t last = map.separate ? first + 1 : map.image.channels;
    for (size_t site = 0; site < map.columns.sites; ++site) {
      size_t pixel;
      Status status = walk.source(site, tap, pixel);
      if (status != Status::ok) {
        return status;
      }
      if (pixel == map.image.spatial) {
        continue;
      }
      for (size_t b = 0; b < m.config.batches; ++b) {
        bool active;
        status = map.enabled(data, b, site, active);
        if (status != Status::ok) {
          return status;
        }
        if (!active) {
          continue;
        }
        for (size_t c = first; c < last; ++c) {
          size_t j = map.image.offset(b, c, pixel);
          size_t p = map.columns.offset(b, c, site, tap);
          status = Ratio::read(data, j).accumulate(image[j], patches[p], map.weights[i],
                                                   m.energy_gradient(), sum);
          if (status != Status::ok) {
            return status;
          }
        }
      }
    }
    return Status::ok;
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    spatial::Walk walk;
    Status status = spatial::bind(data, walk);
    if (status != Status::ok) {
      return status;
    }
    auto map = Locations::of(data, walk.grid());
    for (size_t i = range.begin; i < range.end; ++i) {
      Total sum;
      status = coefficient(data, walk, map, i, sum);
      if (status == Status::ok) {
        status = data.write(Model::derivative(AIGPU_PATCH_WEIGHT), i, sum.value(), metrics);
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

using Analysis = batch::Pass<Model, detail::Analysis>;
using Weight = batch::Pass<Model, detail::Weight>;

} // namespace aigpu::dnn::patch

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "forward.hpp"

namespace aigpu::dnn::contrast::detail {

/// The two retrieval directions need separate denominators. Neither
/// the number of active candidates nor the sum of example weights
/// is necessarily equal to the number of supervised anchors.
struct Objective {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model&) {
    return 1;
  }

  static size_t elements(const Model& model) {
    return 1 + model.count(DLeftWeight) + model.count(DRightWeight);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    if (range.begin != 0 || range.end != 1) {
      return Status::invalid_argument;
    }
    size_t counts[2]{};
    Total sums[2];
    const auto& model = data.model;
    const auto& cfg = model.config;
    for (size_t i = 0; i < model.rows(); ++i) {
      auto index = Index::at(model, i);
      Partition row;
      auto status = Partition::load(data, index, row);
      if (status != Status::ok) {
        return status;
      }
      if (row.matched()) {
        ++counts[index.direction()];
        ffn::multiply(sums[index.direction()], row.loss, index.weight(data));
      }
    }
    Total total;
    auto factors = data.temporary(Factors);
    for (size_t i = 0; i < 2; ++i) {
      double coefficient = i ? cfg.right_factor : cfg.left_factor;
      if (!model.has(AIGPU_CONTRAST_SUM) && counts[i]) {
        coefficient /= counts[i];
      }
      total.merge(scaled(sums[i], coefficient));
      if (factors.data) {
        factors[i] = coefficient * data.source(Upstream)[0];
      }
    }
    auto status = data.write(Loss, 0, total.value(), metrics);
    if (status != Status::ok || !model.wants(AIGPU_CONTRAST_D_LEFT_WEIGHT
                                            | AIGPU_CONTRAST_D_RIGHT_WEIGHT)) {
      return status;
    }
    for (size_t i = 0; i < model.rows(); ++i) {
      auto index = Index::at(model, i);
      size_t slot = index.left ? DLeftWeight : DRightWeight;
      if (model.count(slot)) {
        Partition row;
        status = Partition::load(data, index, row);
        if (status == Status::ok) {
          status = data.write(slot, index.local, factors[index.direction()]*row.loss, metrics);
        }
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::contrast::detail

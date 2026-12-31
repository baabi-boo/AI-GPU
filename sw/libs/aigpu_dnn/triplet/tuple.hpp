// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "distance.hpp"

namespace aigpu::dnn::triplet::detail {

struct Tuple {
  size_t rows[3]{UINT32_MAX, UINT32_MAX, UINT32_MAX};
  bool swap = false;
  double positive = 0;
  double negative = 0;
  double loss = 0;
  double slope = 0;

  bool present() const {
    return rows[0] != UINT32_MAX;
  }

  bool active(const Config& config) const {
    return present() && (config.temperature > 0 || slope > 0);
  }

  bool valid(size_t count) const {
    if (!present()) {
      return rows[1] == UINT32_MAX && rows[2] == UINT32_MAX;
    }
    return rows[0] < count && rows[1] < count && rows[2] < count
        && rows[0] != rows[1] && rows[0] != rows[2] && rows[1] != rows[2];
  }

  Status evaluate(const Data& data, size_t item, const Distance& pos, const Distance& neg) {
    const auto& c = data.model.config;
    auto margins = data.source(Margin);
    Total difference = pos.minus(neg, c.distance);
    difference.add(margins[margins.size == 1 ? 0 : item]);
    positive = pos.value;
    negative = neg.value;
    double z = difference.value();
    double temperature = c.temperature;
    if (temperature) {
      double u = z/temperature;
      loss = (z > 0 ? z : 0) + temperature * log1p(exp(-__builtin_fabs(u)));
      slope = ffn::Logistic::evaluate(u).high;
    } else {
      loss = z > 0 ? z : 0;
      slope = z > 0;
    }
    return __builtin_isfinite(loss) && __builtin_isfinite(slope) ? Status::ok : Status::overflow;
  }

  void store(const Data& data, size_t item) const {
    auto out = data.temporary(Selected).data + item*Model::tuple_words;
    for (size_t j = 0; j < 3; ++j) {
      out[j] = rows[j];
    }
    out[3] = swap;
    out[4] = positive;
    out[5] = negative;
    out[6] = loss;
    out[7] = slope;
  }

  static Status load(const Data& data, size_t item, Tuple& result) {
    if (item >= data.model.config.items) {
      return Status::invalid_argument;
    }
    auto p = data.temporary(Selected).data + item*Model::tuple_words;
    Tuple t;
    for (size_t j = 0; j < 3; ++j) {
      if (!(p[j] >= 0 && p[j] <= UINT32_MAX) || size_t(p[j]) != p[j]) {
        return Status::malformed;
      }
      t.rows[j] = size_t(p[j]);
    }
    if (!t.valid(data.model.config.rows) || !(p[3] == 0 || p[3] == 1)
        || !(p[7] >= 0 && p[7] <= 1)) {
      return Status::malformed;
    }
    for (size_t j = 4; j <= 6; ++j) {
      if (!__builtin_isfinite(p[j]) || p[j] < 0) {
        return Status::malformed;
      }
    }
    t.swap = p[3] != 0;
    t.positive = p[4];
    t.negative = p[5];
    t.loss = p[6];
    t.slope = p[7];
    if (!t.present() && (t.swap || t.positive || t.negative || t.loss || t.slope)) {
      return Status::malformed;
    }
    result = t;
    return Status::ok;
  }

  Status report(const Data& data, size_t item, Metrics& metrics) const {
    double values[8] = {
      present() ? double(rows[0]) : -1, present() ? double(rows[1]) : -1,
      present() ? double(rows[2]) : -1, double(swap), positive, negative,
      loss, double(active(data.model.config))
    };
    for (size_t j = 0; j < 8; ++j) {
      auto status = data.write(Report, item*8+j, values[j], metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

static_assert(Model::tuple_words == 8);

inline double weight(const Data& data, size_t item) {
  auto values = data.source(Weights);
  return values.data ? values[item] : 1.;
}

inline double seed(const Data& data, size_t item) {
  return data.temporary(Multiplier)[0] * weight(data, item);
}

} // namespace aigpu::dnn::triplet::detail

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "reverse.hpp"

namespace aigpu::dnn::pcen {

namespace detail {

/// Parameter arrays can be shared independently. Each destination
/// element owns its complete reduction across examples and, when
/// shared, channels. The sum order is independent of grid geometry.
struct Reduce {
  static bool required(const Model& model) {
    return model.parameters() != 0;
  }

  static size_t tasks(const Model& model) {
    size_t cells = 0;
    for (size_t i = DSmoothing; i <= DEpsilon; ++i) {
      cells += model.count(i);
    }
    return cells;
  }

  static size_t elements(const Model& model) {
    return tasks(model);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    const auto& cfg = data.model.config;
    size_t offset = 0;
    size_t part = 0;
    for (size_t i = DSmoothing; i <= DEpsilon; ++i) {
      size_t size = data.model.count(i);
      if (!size) {
        continue;
      }
      size_t begin = range.begin > offset ? range.begin : offset;
      size_t end = range.end < offset+size ? range.end : offset+size;
      for (size_t j = begin; j < end; ++j) {
        size_t first = j-offset;
        size_t stop = size == 1 ? cfg.channels : first+1;
        Total sum;
        for (size_t b = 0; b < cfg.batches; ++b) {
          auto partials = Record(data, b).row(ParameterSums, part);
          for (size_t c = first; c < stop; ++c) {
            sum.merge(partials.get(c));
          }
        }
        auto status = data.write(i, first, sum.value(), metrics);
        if (status != Status::ok) {
          return status;
        }
      }
      offset += size;
      ++part;
    }
    return Status::ok;
  }
};

} // namespace detail

using Reduce = batch::Pass<Model, detail::Reduce>;

} // namespace aigpu::dnn::pcen

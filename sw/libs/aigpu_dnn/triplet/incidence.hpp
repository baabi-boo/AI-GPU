// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "mining.hpp"

namespace aigpu::dnn::triplet::detail {

/// A compressed adjacency list groups each active triple by all
/// three of its embedding rows. This permits a race-free gather on
/// reuse-heavy explicit batches without a second mining pass.
struct Adjacency {
  double* offsets;
  double* cursor;
  double* items;
  size_t rows;
  size_t capacity;

  static Adjacency from(const Data& data) {
    return {data.temporary(Boundaries).data, data.temporary(Cursor).data,
            data.temporary(Incidence).data, data.model.config.rows,
            data.temporary(Incidence).size};
  }

  void clear() const {
    if (offsets) {
      for (size_t i = 0; i <= rows; ++i) {
        offsets[i] = 0;
      }
    }
  }

  void count(const Tuple& tuple) const {
    if (offsets && tuple.present() && tuple.slope) {
      for (size_t row : tuple.rows) {
        ++offsets[row+1];
      }
    }
  }

  Status index(const Data& data) const {
    if (!offsets) {
      return Status::ok;
    }
    for (size_t i = 0; i < rows; ++i) {
      cursor[i] = offsets[i];
      offsets[i+1] += offsets[i];
    }
    if (offsets[rows] > capacity) {
      return Status::insufficient_storage;
    }
    for (size_t i = 0; i < data.model.config.items; ++i) {
      Tuple tuple;
      auto status = Tuple::load(data, i, tuple);
      if (status != Status::ok) {
        return status;
      }
      if (!tuple.present() || !tuple.slope) {
        continue;
      }
      for (size_t row : tuple.rows) {
        size_t address = size_t(cursor[row]++);
        if (address >= capacity) {
          return Status::malformed;
        }
        items[address] = i;
      }
    }
    return Status::ok;
  }

  Status range(size_t row, Interval& result) const {
    if (!offsets || row >= rows) {
      return Status::invalid_argument;
    }
    double first = offsets[row];
    double end = offsets[row+1];
    if (!(first >= 0 && first <= end && end <= capacity && end <= 3.*UINT32_MAX)
        || size_t(first) != first || size_t(end) != end) {
      return Status::malformed;
    }
    result = {size_t(first), size_t(end)};
    return Status::ok;
  }
};

struct Objective {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model&) {
    return 1;
  }

  static size_t elements(const Model& model) {
    return 1 + model.count(DMargin) + model.count(DWeights);
  }

  static Status run(const Data& data, Interval range, Metrics& metrics) {
    if (range.begin != 0 || range.end != 1) {
      return Status::invalid_argument;
    }
    const auto& c = data.model.config;
    Adjacency adjacency = Adjacency::from(data);
    adjacency.clear();
    Total sum;
    size_t count = 0;
    for (size_t i = 0; i < c.items; ++i) {
      Tuple tuple;
      auto status = Tuple::load(data, i, tuple);
      if (status != Status::ok) {
        return status;
      }
      if (tuple.present()) {
        ffn::multiply(sum, tuple.loss, weight(data, i));
        count += c.reduction != AIGPU_TRIPLET_ACTIVE_MEAN || tuple.active(c);
        adjacency.count(tuple);
      }
    }
    double divisor = count && c.reduction != AIGPU_TRIPLET_SUM ? count : 1;
    auto status = data.write(Loss, 0, sum.value()/divisor, metrics);
    if (status != Status::ok || !c.gradients) {
      return status;
    }
    data.temporary(Multiplier)[0] = data.source(Upstream)[0]/divisor;
    status = adjacency.index(data);
    if (status == Status::ok && data.model.wants(AIGPU_TRIPLET_D_WEIGHTS | AIGPU_TRIPLET_D_MARGIN)) {
      status = derivatives(data, metrics);
    }
    return status;
  }

private:
  static Status derivatives(const Data& data, Metrics& metrics) {
    const auto& m = data.model;
    Total margin;
    for (size_t i = 0; i < m.config.items; ++i) {
      Tuple tuple;
      auto status = Tuple::load(data, i, tuple);
      if (status == Status::ok && m.wants(AIGPU_TRIPLET_D_WEIGHTS)) {
        status = data.write(DWeights, i, data.temporary(Multiplier)[0]*tuple.loss, metrics);
      }
      if (status == Status::ok && m.wants(AIGPU_TRIPLET_D_MARGIN)) {
        if (m.has(AIGPU_TRIPLET_MARGINS)) {
          status = data.write(DMargin, i, seed(data, i)*tuple.slope, metrics);
        } else {
          ffn::multiply(margin, seed(data, i), tuple.slope);
        }
      }
      if (status != Status::ok) {
        return status;
      }
    }
    if (m.wants(AIGPU_TRIPLET_D_MARGIN) && !m.has(AIGPU_TRIPLET_MARGINS)) {
      return data.write(DMargin, 0, margin.value(), metrics);
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::triplet::detail

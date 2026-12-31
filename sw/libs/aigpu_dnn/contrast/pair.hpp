// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "model.hpp"
#include "../ffn/arithmetic.hpp"

namespace aigpu::dnn::contrast::detail {

inline Total difference(Total x, Total y) {
  x.add(-y.high);
  x.add(-y.low);
  return x;
}

inline Total scaled(Total x, double factor) {
  Total out;
  ffn::multiply(out, x.high, factor);
  ffn::multiply(out, x.low, factor);
  return out;
}

inline Total product(Total x, Total y) {
  auto z = scaled(x, y.high);
  z.merge(scaled(x, y.low));
  return z;
}

/// An index includes which bank it belongs to. The global ordering
/// of partitions and partials is left anchors followed by right.
struct Index {
  bool left;
  size_t local;

  static Index at(const Model& model, size_t row) {
    size_t n = model.config.left_rows;
    return row < n ? Index{true, row} : Index{false, row-n};
  }

  size_t position(const Model& model) const {
    return local + (left ? 0 : model.config.left_rows);
  }

  size_t candidates(const Model& model) const {
    return left ? model.config.right_rows : model.config.left_rows;
  }

  size_t direction() const {
    return left ? 0 : 1;
  }

  Index opposite(size_t other) const {
    return {!left, other};
  }

  double weight(const Data& data) const {
    auto values = data.source(left ? LeftWeight : RightWeight);
    return values.data ? values[local] : 1.;
  }

  double bias(const Data& data) const {
    auto values = data.source(left ? LeftBias : RightBias);
    return values.data ? values[local] : 0.;
  }

  const float* source(const Data& data) const {
    return data.source(left ? Left : Right).data + local*data.model.config.features;
  }
};

struct Label {
  uint32_t id;
  bool implicit = false;

  static Label get(const Data& data, Index index) {
    auto ids = data.planes[index.left ? LeftIds : RightIds].as<const uint32_t>();
    return {ids.data ? ids[index.local] : uint32_t(index.local), !ids.data};
  }

  bool active() const {
    return id != UINT32_MAX;
  }

  bool ordinary() const {
    return implicit || id < UINT32_MAX-1;
  }

  bool matches(Label other) const {
    return ordinary() && id == other.id;
  }
};

/// Retain the squared norm outside the dominant coordinate for a
/// well-conditioned diagonal in the transpose, even when the dominant
/// value would round to one after normalization.
struct Norm {
  size_t pivot = 0;
  double length = 1;
  double remainder = 0;
  double tail = 0;

  static Norm measure(const float* x, size_t n, double epsilon) {
    Norm norm;
    for (size_t d = 1; d < n; ++d) {
      if (kernels::magnitude(x[d]) > kernels::magnitude(x[norm.pivot])) {
        norm.pivot = d;
      }
    }
    Total sum{epsilon, 0};
    for (size_t d = 0; d < n; ++d) {
      if (d != norm.pivot) {
        sum.add(double(x[d]) * x[d]);
      }
    }
    norm.remainder = sum.value();
    double largest = kernels::magnitude(x[norm.pivot]);
    sum.add(largest*largest);
    norm.length = sqrt(sum.value());
    norm.tail = norm.remainder / (norm.length * (norm.length + largest));
    return norm;
  }

  Total component(const float* x, size_t d) const {
    if (d == pivot && tail > 0 && tail < .125) {
      return x[d] < 0 ? Total{-1, tail} : Total{1, -tail};
    }
    return {x[d] / length, 0};
  }

  void save(double* words) const {
    words[0] = pivot;
    words[1] = length;
    words[2] = remainder;
    words[3] = tail;
  }

  static Status load(const double* words, size_t features, Norm& out) {
    if (!(words[0] >= 0 && words[0] < features && words[0] <= UINT32_MAX)
        || uint32_t(words[0]) != words[0] || !(words[1] > 0 && words[2] > 0)
        || !__builtin_isfinite(words[1]) || !__builtin_isfinite(words[2])
        || !(words[3] >= 0 && words[3] <= 1.000000000000001)) {
      return Status::malformed;
    }
    out = {size_t(words[0]), words[1], words[2], words[3]};
    return Status::ok;
  }
};

struct Vector {
  Index index{};
  Label label{};
  const float* raw = nullptr;
  double bias = 0;
  Norm norm{};

  Status open(const Data& data, Index row) {
    const auto& model = data.model;
    if (row.local >= (row.left ? model.config.left_rows : model.config.right_rows)) {
      return Status::invalid_argument;
    }
    index = row;
    label = Label::get(data, row);
    raw = row.source(data);
    bias = row.bias(data);
    if (model.normalized()) {
      auto storage = data.temporary(Normalizers);
      size_t offset = row.position(model)*model.norm_words;
      return Norm::load(storage.data + offset, model.config.features, norm);
    }
    return Status::ok;
  }

  Total operator[](size_t d) const {
    return norm.component(raw, d);
  }
};

struct Scoring {
  size_t features;
  bool distance;
  double scale;
  double margin;
  const float* metric;

  static Scoring from(const Data& data) {
    return {data.model.config.features, data.model.distance(), data.source(Scale)[0],
            data.model.config.margin, data.source(Metric).data};
  }

  double gain(size_t d) const {
    return metric ? metric[d] : 1;
  }

  Total feature(Total x, Total y) const {
    if (!distance) {
      return product(x, y);
    }
    Total gap = difference(x, y);
    return scaled(product(gap, gap), -.5);
  }

  Total similarity(const Vector& x, const Vector& y) const {
    Total result;
    for (size_t d = 0; d < features; ++d) {
      result.merge(scaled(feature(x[d], y[d]), gain(d)));
    }
    return result;
  }

  Total logit(Total similarity, const Vector& target, bool positive) const {
    Total score = scaled(similarity, scale);
    score.add(target.bias);
    if (positive) {
      score.add(-margin);
    }
    return score;
  }
};

struct Prepare {
  static bool required(const Model&) {
    return true;
  }

  static size_t tasks(const Model& model) {
    return model.rows();
  }

  static size_t elements(const Model&) {
    return 0;
  }

  static Status run(const Data& data, Interval range, Metrics&) {
    if (!(data.source(Scale)[0] > 0)) {
      return Status::invalid_argument;
    }
    if (!range.begin) {
      auto metric = data.source(Metric);
      for (size_t d = 0; d < metric.size; ++d) {
        if (metric[d] < 0) {
          return Status::invalid_argument;
        }
      }
    }
    const auto& model = data.model;
    for (size_t i = range.begin; i < range.end; ++i) {
      auto index = Index::at(model, i);
      if (index.weight(data) < 0) {
        return Status::invalid_argument;
      }
      if (model.normalized()) {
        auto norm = Norm::measure(index.source(data), model.config.features, model.config.epsilon);
        norm.save(data.temporary(Normalizers).data + i*model.norm_words);
      }
    }
    return Status::ok;
  }
};

} // namespace aigpu::dnn::contrast::detail

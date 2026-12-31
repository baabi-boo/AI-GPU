// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "aigpu_flash/training.hpp"
#include "tensor_fixture.hpp"

#include <functional>
#include <numeric>

namespace reference {

using namespace tensor_fixture;
using namespace aigpu::flash;

inline std::vector<float> values(size_t size, unsigned seed, float scale = 0.0625f) {
  auto result = signal(size, seed);
  for (auto& v : result) {
    v *= scale;
  }
  return result;
}

struct Result {
  std::vector<float> output;
  std::vector<float> log_partition;
  std::vector<float> entropy;
  std::vector<float> peak;
  std::vector<float> probability;
  std::vector<double> weights;
  double loss = 0;
};

/// Deliberately materialize a dense FP64 probability matrix for small tests.
/// Visibility and keep decisions are supplied independently of kernel masks.
struct Model {
  Geometry shape;
  size_t q_rows;
  size_t k_rows;
  std::vector<Sequence> bounds;
  std::vector<float> q_data;
  std::vector<float> k_data;
  std::vector<float> v_data;
  std::vector<float> slopes;
  std::vector<float> temperatures;
  std::vector<float> bias;
  std::vector<float> dy;
  std::vector<float> dz;
  std::vector<float> dh;
  std::vector<uint8_t> eligible;
  std::vector<uint8_t> kept;
  std::vector<Coefficients> rotations;
  uint32_t rotated = 0;
  uint32_t start = 0;
  Pairing pairing = Pairing::interleaved;
  BiasScope scope = BiasScope::entry;
  float scale = 0.375f;
  float cap = 2;
  float dropout = 1;

  explicit Model(Geometry grid)
      : shape(grid)
      , q_rows(grid.batches * grid.queries * grid.heads)
      , k_rows(grid.batches * grid.keys * grid.kv_heads)
      , bounds(grid.batches, {grid.queries, grid.keys})
      , q_data(values(q_rows * grid.width, 1))
      , k_data(values(k_rows * grid.width, 2))
      , v_data(values(k_rows * grid.values, 3))
      , slopes(values(grid.heads, 4, 0.015625f))
      , temperatures(grid.heads)
      , bias(values(q_rows * grid.keys, 5, 0.03125f))
      , dy(values(q_rows * grid.values, 6))
      , dz(q_rows, 0)
      , dh(q_rows, 0)
      , eligible(q_rows * grid.keys, 1)
      , kept(q_rows * grid.keys, 1) {
    for (size_t h = 0; h < grid.heads; ++h) {
      temperatures[h] = (h % 7 + 2) * 0.25f;
    }
  }

  size_t offset(size_t b, size_t t, size_t h, size_t times, size_t heads) const {
    size_t base = b * times * heads;
    return base + (shape.order == Order::token_major ? t * heads + h : h * times + t);
  }

  void angles(uint32_t first, uint32_t features, uint32_t positions, Pairing style) {
    start = first;
    rotated = features;
    pairing = style;
    rotations.clear();
    for (uint32_t pos = 0; pos < positions; ++pos) {
      for (uint32_t i = 0; i < features; i += 2) {
        double a = pos / std::pow(10000.0, double(i) / features);
        rotations.push_back({float(std::cos(a)), float(std::sin(a))});
      }
    }
  }

  std::vector<double> vector(const std::vector<float>& source, size_t row, size_t position) const {
    auto first = source.begin() + row * shape.width;
    std::vector<double> data(first, first + shape.width);
    for (size_t p = 0; p < rotated / 2; ++p) {
      size_t x = start + (pairing == Pairing::interleaved ? 2 * p : p);
      size_t y = x + (pairing == Pairing::interleaved ? 1 : rotated / 2);
      const auto& table = rotations.at(position * (rotated / 2) + p);
      double a = data[x];
      double b = data[y];
      data[x] = a * table.cosine - b * table.sine;
      data[y] = b * table.cosine + a * table.sine;
    }
    return data;
  }

  size_t bias_rows() const {
    return scope == BiasScope::shared ? 1 : scope == BiasScope::head ? shape.heads : q_rows;
  }

  Result compute() const {
    Result result;
    result.output.resize(q_rows * shape.values);
    result.log_partition.resize(q_rows);
    result.entropy.resize(q_rows);
    result.peak.resize(q_rows);
    result.probability.resize(q_rows);
    result.weights.resize(q_rows * shape.keys);
    for (size_t b = 0; b < shape.batches; ++b) {
      for (size_t h = 0; h < shape.heads; ++h) {
        for (size_t t = 0; t < bounds[b].queries; ++t) {
          row(b, t, h, result);
        }
      }
    }
    return result;
  }

  void row(size_t b, size_t t, size_t h, Result& result) const {
    size_t r = offset(b, t, h, shape.queries, shape.heads);
    size_t qpos = t + bounds[b].query_origin;
    auto query = vector(q_data, r, qpos);
    size_t group = h * shape.kv_heads / shape.heads;
    size_t bias_row = scope == BiasScope::shared ? 0 : scope == BiasScope::head ? h : r;
    auto weights = result.weights.data() + r * shape.keys;
    double peak = -INFINITY;
    for (size_t j = 0; j < bounds[b].keys; ++j) {
      if (!eligible[r * shape.keys + j]) {
        continue;
      }
      size_t kpos = j + bounds[b].key_origin;
      auto key = vector(k_data, offset(b, j, group, shape.keys, shape.kv_heads), kpos);
      double dot = std::inner_product(query.begin(), query.end(), key.begin(), 0.0);
      double raw = scale * dot * temperatures[h] + slopes[h] * (double(kpos) - qpos);
      if (!bias.empty()) {
        raw += bias[bias_row * shape.keys + j];
      }
      weights[j] = cap ? cap * std::tanh(raw / cap) : raw;
      peak = std::max(peak, weights[j]);
    }
    if (!std::isfinite(peak)) {
      return;
    }
    double mass = 0;
    for (size_t j = 0; j < bounds[b].keys; ++j) {
      if (eligible[r * shape.keys + j]) {
        weights[j] = std::exp(weights[j] - peak);
        mass += weights[j];
      }
    }
    double entropy = 0;
    std::vector<double> projected(shape.values);
    for (size_t j = 0; j < bounds[b].keys; ++j) {
      if (weights[j] > 0) {
        weights[j] /= mass;
        entropy -= weights[j] * std::log(weights[j]);
        if (kept[r * shape.keys + j]) {
          size_t line = offset(b, j, group, shape.keys, shape.kv_heads);
          for (size_t c = 0; c < shape.values; ++c) {
            projected[c] += weights[j] * dropout * v_data[line * shape.values + c];
          }
        }
      }
    }
    double log_z = peak + std::log(mass);
    result.log_partition[r] = log_z;
    result.entropy[r] = entropy;
    result.peak[r] = peak;
    result.probability[r] = 1 / mass;
    result.loss += dz[r] * log_z + dh[r] * entropy;
    for (size_t c = 0; c < shape.values; ++c) {
      size_t index = r * shape.values + c;
      result.output[index] = projected[c];
      result.loss += projected[c] * dy[index];
    }
  }

  double derivative(float& parameter) const {
    float old = parameter;
    constexpr float h = 0x1p-12f;
    parameter = old + h;
    double high = compute().loss;
    float hi = parameter;
    parameter = old - h;
    double low = compute().loss;
    float lo = parameter;
    parameter = old;
    return (high - low) / (double(hi) - lo);
  }

  std::vector<float> derivatives(std::vector<float>& parameters) const {
    std::vector<float> output;
    for (auto& parameter : parameters) {
      output.push_back(derivative(parameter));
    }
    return output;
  }

  std::vector<float> head_gradients() {
    std::vector<float> output;
    for (size_t i = 0; i < shape.heads; ++i) {
      output.push_back(derivative(temperatures[i]));
      output.push_back(derivative(slopes[i]));
    }
    return output;
  }

  std::vector<float> shared_gradients() {
    return {float(derivative(scale)), cap ? float(derivative(cap)) : 0};
  }
};

inline std::vector<uint8_t> bitmap(const std::vector<uint8_t>& flags, size_t width) {
  size_t stride = (width + 7) / 8;
  std::vector<uint8_t> result(flags.size() / width * stride);
  for (size_t i = 0; i < flags.size(); ++i) {
    if (flags[i]) {
      result[i / width * stride + (i % width) / 8] |= 1 << (i % width % 8);
    }
  }
  return result;
}

} // namespace reference

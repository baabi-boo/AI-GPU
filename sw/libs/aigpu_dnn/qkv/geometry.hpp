// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "native.h"
#include "../summary.hpp"
#include "../../aigpu_flash/rotary.hpp"

namespace aigpu::dnn::qkv {

using Configuration = aigpu_qkv_shape;
using Sizes = aigpu_qkv_sizes;
using Arrays = aigpu_qkv_arrays;

enum class Stream : uint32_t { query, key, value };

struct Head {
  uint32_t token = 0;
  uint32_t head = 0;
  Stream stream = Stream::query;
};

struct Feature {
  Head row;
  uint32_t column = 0;
};

/// The packed layout, head tensor layout and saved-statistic order
/// are independent. Each has one address formula in this descriptor.
struct alignas(8) Geometry {
  Configuration config{};

  bool has(uint32_t flags) const {
    return (config.flags & flags) != 0;
  }

  bool wants(uint32_t gradient) const {
    return (config.gradients & gradient) != 0;
  }

  bool normalized() const {
    return config.normalization != AIGPU_QKV_LINEAR;
  }

  bool saves_norm() const {
    return normalized() && wants(AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL | AIGPU_QKV_D_BIAS
                                  | AIGPU_QKV_D_Q_GAIN | AIGPU_QKV_D_K_GAIN | AIGPU_QKV_D_ROTARY);
  }

  bool saves_pullback() const {
    return normalized() && wants(AIGPU_QKV_D_BIAS);
  }

  bool has_pullback() const {
    return wants(AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL) || saves_pullback();
  }

  bool has_affine_gradient(Stream stream) const {
    if (stream == Stream::value) {
      return false;
    }
    return stream == Stream::query ? wants(AIGPU_QKV_D_Q_GAIN | AIGPU_QKV_D_Q_BIAS)
                                   : wants(AIGPU_QKV_D_K_GAIN | AIGPU_QKV_D_K_BIAS);
  }

  size_t tokens() const {
    return size_t(config.batches) * config.tokens;
  }

  size_t heads(Stream stream) const {
    return stream == Stream::query ? config.heads : config.kv_heads;
  }

  size_t width(Stream stream) const {
    return stream == Stream::value ? config.values : config.width;
  }

  size_t columns(Stream stream) const {
    return heads(stream) * width(stream);
  }

  size_t channels() const {
    return columns(Stream::query) + columns(Stream::key) + columns(Stream::value);
  }

  size_t elements(Stream stream) const {
    return tokens() * columns(stream);
  }

  size_t input_cells() const {
    return tokens() * channels();
  }

  size_t affine_count(Stream stream) const {
    if (stream == Stream::value) {
      return 0;
    }
    uint32_t flags = stream == Stream::query ? AIGPU_QKV_Q_GAIN | AIGPU_QKV_Q_BIAS
                                            : AIGPU_QKV_K_GAIN | AIGPU_QKV_K_BIAS;
    if (!has(flags)) {
      return 0;
    }
    return has(AIGPU_QKV_PER_HEAD) ? columns(stream) : config.width;
  }

  size_t rotor_cells() const {
    return size_t(config.positions) * config.rotary_features;
  }

  size_t head_count() const {
    return size_t(config.heads) + 2 * size_t(config.kv_heads);
  }

  size_t tasks() const {
    return tokens() * head_count();
  }

  size_t records() const {
    return tokens() * (size_t(config.heads) + config.kv_heads);
  }

  Status check() const {
    constexpr uint32_t valid_flags = AIGPU_QKV_RESIDUAL | AIGPU_QKV_BIAS | AIGPU_QKV_Q_GAIN
                                   | AIGPU_QKV_K_GAIN | AIGPU_QKV_Q_BIAS | AIGPU_QKV_K_BIAS
                                   | AIGPU_QKV_PER_HEAD | AIGPU_QKV_UNIT_OFFSET | AIGPU_QKV_GROUPED
                                   | AIGPU_QKV_ENABLED | AIGPU_QKV_POSITION_IDS;
    constexpr uint32_t valid_gradients = AIGPU_QKV_D_INPUT | AIGPU_QKV_D_RESIDUAL | AIGPU_QKV_D_BIAS
                                       | AIGPU_QKV_D_Q_GAIN | AIGPU_QKV_D_K_GAIN | AIGPU_QKV_D_Q_BIAS
                                       | AIGPU_QKV_D_K_BIAS | AIGPU_QKV_D_ROTARY;
    const auto& c = config;
    if (c.reserved || (c.flags & ~valid_flags) || (c.gradients & ~valid_gradients)
        || c.order > AIGPU_ATTN_TOKEN_MAJOR || c.normalization > AIGPU_QKV_LAYER
        || c.pairing > AIGPU_ATTN_ROTARY_SPLIT_HALF) {
      return Status::unsupported;
    }
    if (!c.batches || !c.tokens || !c.heads || !c.kv_heads || c.heads % c.kv_heads
        || !c.width || !c.values) {
      return Status::invalid_shape;
    }
    if (!kernels::finite(c.beta) || !kernels::finite(c.epsilon)) {
      return Status::nonfinite;
    }
    if ((!has(AIGPU_QKV_RESIDUAL) && c.beta != 0)
        || (normalized() ? c.epsilon <= 0 : c.epsilon != 0)
        || (has(AIGPU_QKV_UNIT_OFFSET) && !has(AIGPU_QKV_Q_GAIN | AIGPU_QKV_K_GAIN))
        || (has(AIGPU_QKV_PER_HEAD)
            && !has(AIGPU_QKV_Q_GAIN | AIGPU_QKV_K_GAIN | AIGPU_QKV_Q_BIAS | AIGPU_QKV_K_BIAS))) {
      return Status::invalid_argument;
    }
    if ((wants(AIGPU_QKV_D_RESIDUAL) && !has(AIGPU_QKV_RESIDUAL))
        || (wants(AIGPU_QKV_D_BIAS) && !has(AIGPU_QKV_BIAS))
        || (wants(AIGPU_QKV_D_Q_GAIN) && !has(AIGPU_QKV_Q_GAIN))
        || (wants(AIGPU_QKV_D_K_GAIN) && !has(AIGPU_QKV_K_GAIN))
        || (wants(AIGPU_QKV_D_Q_BIAS) && !has(AIGPU_QKV_Q_BIAS))
        || (wants(AIGPU_QKV_D_K_BIAS) && !has(AIGPU_QKV_K_BIAS))) {
      return Status::invalid_argument;
    }
    if (c.rotary_features) {
      if (c.rotary_features % 2 || !c.positions || c.first_feature >= c.width
          || c.rotary_features > c.width - c.first_feature
          || c.positions - 1 > UINT32_MAX - c.first_position
          || (!has(AIGPU_QKV_POSITION_IDS | AIGPU_QKV_ENABLED) && c.tokens > c.positions)) {
        return Status::invalid_shape;
      }
    } else if (c.pairing || c.positions || c.first_position || c.first_feature
               || wants(AIGPU_QKV_D_ROTARY) || has(AIGPU_QKV_POSITION_IDS)) {
      return Status::invalid_argument;
    }
    return bounds();
  }

  Status head(size_t task, Head& result) const {
    if (task >= tasks()) {
      return Status::invalid_argument;
    }
    uint32_t token = task / head_count();
    size_t rank = task % head_count();
    if (rank < config.heads) {
      result = {token, static_cast<uint32_t>(rank), Stream::query};
    } else {
      rank -= config.heads;
      Stream stream = rank < config.kv_heads ? Stream::key : Stream::value;
      result = {token, static_cast<uint32_t>(rank % config.kv_heads), stream};
    }
    return Status::ok;
  }

  /// Address formulas below assume a validated geometry and head.
  size_t start(Head row) const {
    size_t base = size_t(row.token) * channels();
    if (has(AIGPU_QKV_GROUPED)) {
      size_t ratio = config.heads / config.kv_heads;
      size_t stride = (ratio + 1) * config.width + config.values;
      if (row.stream == Stream::query) {
        return base + row.head / ratio * stride + row.head % ratio * config.width;
      }
      return base + row.head * stride + (ratio + (row.stream == Stream::value)) * config.width;
    }
    if (row.stream != Stream::query) {
      base += columns(Stream::query);
    }
    if (row.stream == Stream::value) {
      base += columns(Stream::key);
    }
    return base + row.head * width(row.stream);
  }

  Status feature(size_t channel, Feature& result) const {
    if (channel >= channels()) {
      return Status::invalid_argument;
    }
    size_t base_head = 0;
    size_t first_key = columns(Stream::query);
    size_t first_value = first_key + columns(Stream::key);
    if (has(AIGPU_QKV_GROUPED)) {
      size_t stride = channels() / config.kv_heads;
      base_head = channel / stride;
      channel %= stride;
      first_key /= config.kv_heads;
      first_value /= config.kv_heads;
    }
    Head row;
    if (channel < first_key) {
      row.stream = Stream::query;
      row.head = base_head * (config.heads / config.kv_heads) + channel / config.width;
    } else if (channel < first_value) {
      row.stream = Stream::key;
      channel -= first_key;
      row.head = base_head + channel / config.width;
    } else {
      row.stream = Stream::value;
      channel -= first_value;
      row.head = base_head + channel / config.values;
    }
    result = {row, static_cast<uint32_t>(channel % width(row.stream))};
    return Status::ok;
  }

  size_t output_start(Head row) const {
    size_t line;
    if (config.order == AIGPU_ATTN_TOKEN_MAJOR) {
      line = size_t(row.token) * heads(row.stream) + row.head;
    } else {
      size_t batch = row.token / config.tokens;
      size_t time = row.token % config.tokens;
      line = (batch * heads(row.stream) + row.head) * config.tokens + time;
    }
    return line * width(row.stream);
  }

  size_t parameter(Head row, size_t feature) const {
    return has(AIGPU_QKV_PER_HEAD) ? size_t(row.head) * config.width + feature : feature;
  }

  size_t record(Head row) const {
    return row.token * (size_t(config.heads) + config.kv_heads)
         + (row.stream == Stream::query ? 0 : config.heads) + row.head;
  }

private:
  Status bounds() const {
    const auto& c = config;
    constexpr size_t limit = PTRDIFF_MAX / sizeof(float);
    size_t rows;
    size_t q;
    size_t k;
    size_t v;
    size_t total;
    size_t angles;
    if (!kernels::checked_mul(c.batches, c.tokens, rows)
        || !kernels::checked_mul(c.heads, c.width, q)
        || !kernels::checked_mul(c.kv_heads, c.width, k)
        || !kernels::checked_mul(c.kv_heads, c.values, v)
        || !kernels::checked_add(q, k, total) || !kernels::checked_add(total, v, total)
        || !kernels::checked_mul(c.positions, c.rotary_features, angles)
        || rows > UINT32_MAX || rows > limit / total || angles > limit) {
      return Status::overflow;
    }
    return Status::ok;
  }
};

static_assert(sizeof(Geometry) == 72 && sizeof(Sizes) == 104 && sizeof(Arrays) == 24 * sizeof(void*));

} // namespace aigpu::dnn::qkv

// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "statistics.hpp"

namespace aigpu::dnn::qkv {

/// Physical slot order keeps the 64-bit records naturally aligned.
/// The optional activation mask occupies the final byte section.
enum Slot : size_t {
  NormalTape,
  DeltaTape,
  Starts,
  Permutation,
  Query,
  Key,
  Value,
  DInput,
  DResidual,
  DBias,
  DQGain,
  DKGain,
  DQBias,
  DKBias,
  DRotary,
  Input,
  Residual,
  Bias,
  QGain,
  KGain,
  QBias,
  KBias,
  Rotary,
  Positions,
  GQuery,
  GKey,
  GValue,
  Enabled,
  Slots
};

inline constexpr bool uploaded(size_t slot) {
  return slot == Starts || slot == Permutation || (slot >= Input && slot < Slots);
}

inline constexpr bool exported(size_t slot) {
  return slot >= Query && slot < Input;
}

inline constexpr size_t alignment(size_t slot) {
  if (slot == NormalTape || slot == DeltaTape) {
    return alignof(Normal);
  }
  if (slot == Enabled) {
    return 1;
  }
  return alignof(float);
}

inline constexpr size_t item_bytes(size_t slot) {
  if (slot == NormalTape) {
    return sizeof(Normal);
  }
  if (slot == DeltaTape) {
    return sizeof(Delta);
  }
  return slot == Enabled ? 1 : sizeof(float);
}

inline size_t count(const Geometry& g, size_t slot) {
  switch (slot) {
  case NormalTape:
    return g.saves_norm() ? g.records() : 0;
  case DeltaTape:
    return g.saves_pullback() ? g.records() : 0;
  case Starts:
    return g.wants(AIGPU_QKV_D_ROTARY) ? size_t(g.config.positions) + 1 : 0;
  case Permutation:
    return g.wants(AIGPU_QKV_D_ROTARY) ? g.tokens() : 0;
  case Query:
    return g.elements(Stream::query);
  case Key:
    return g.elements(Stream::key);
  case Value:
    return g.elements(Stream::value);
  case DInput:
    return g.wants(AIGPU_QKV_D_INPUT) ? g.input_cells() : 0;
  case DResidual:
    return g.wants(AIGPU_QKV_D_RESIDUAL) ? g.input_cells() : 0;
  case DBias:
    return g.wants(AIGPU_QKV_D_BIAS) ? g.channels() : 0;
  case DQGain:
    return g.wants(AIGPU_QKV_D_Q_GAIN) ? g.affine_count(Stream::query) : 0;
  case DKGain:
    return g.wants(AIGPU_QKV_D_K_GAIN) ? g.affine_count(Stream::key) : 0;
  case DQBias:
    return g.wants(AIGPU_QKV_D_Q_BIAS) ? g.affine_count(Stream::query) : 0;
  case DKBias:
    return g.wants(AIGPU_QKV_D_K_BIAS) ? g.affine_count(Stream::key) : 0;
  case DRotary:
    return g.wants(AIGPU_QKV_D_ROTARY) ? g.rotor_cells() : 0;
  case Input:
    return g.input_cells();
  case Residual:
    return g.has(AIGPU_QKV_RESIDUAL) ? g.input_cells() : 0;
  case Bias:
    return g.has(AIGPU_QKV_BIAS) ? g.channels() : 0;
  case QGain:
    return g.has(AIGPU_QKV_Q_GAIN) ? g.affine_count(Stream::query) : 0;
  case KGain:
    return g.has(AIGPU_QKV_K_GAIN) ? g.affine_count(Stream::key) : 0;
  case QBias:
    return g.has(AIGPU_QKV_Q_BIAS) ? g.affine_count(Stream::query) : 0;
  case KBias:
    return g.has(AIGPU_QKV_K_BIAS) ? g.affine_count(Stream::key) : 0;
  case Rotary:
    return g.rotor_cells();
  case Positions:
    return g.has(AIGPU_QKV_POSITION_IDS) ? g.tokens() : 0;
  case GQuery:
    return g.config.gradients ? g.elements(Stream::query) : 0;
  case GKey:
    return g.config.gradients ? g.elements(Stream::key) : 0;
  case GValue:
    return g.config.gradients ? g.elements(Stream::value) : 0;
  case Enabled:
    return g.has(AIGPU_QKV_ENABLED) ? g.tokens() : 0;
  default:
    return 0;
  }
}

inline Status extent(const Geometry& g, size_t slot, size_t& bytes) {
  if (slot >= Slots) {
    return Status::invalid_argument;
  }
  if (!kernels::checked_mul(count(g, slot), item_bytes(slot), bytes) || bytes > PTRDIFF_MAX) {
    return Status::overflow;
  }
  return Status::ok;
}

inline Slot destination(Stream stream) {
  return stream == Stream::query ? Query : stream == Stream::key ? Key : Value;
}

inline Slot upstream(Stream stream) {
  return stream == Stream::query ? GQuery : stream == Stream::key ? GKey : GValue;
}

struct alignas(8) Storage {
  Geometry geometry;
  Buffer planes[Slots]{};

  bool overlaps(Region region) const {
    for (const auto& plane : planes) {
      if (plane.region().overlaps(region)) {
        return true;
      }
    }
    return false;
  }

  flash::Rotary rotation() const {
    const auto& c = geometry.config;
    flash::Rotary rotary;
    rotary.table = planes[Rotary];
    rotary.first_position = c.first_position;
    rotary.positions = c.positions;
    rotary.first_feature = c.first_feature;
    rotary.features = c.rotary_features;
    rotary.pairing = static_cast<flash::Pairing>(c.pairing);
    return rotary;
  }

  Status check() const {
    Status status = geometry.check();
    if (status != Status::ok) {
      return status;
    }
    for (size_t slot = 0; slot < Slots; ++slot) {
      size_t bytes;
      status = extent(geometry, slot, bytes);
      if (status == Status::ok) {
        status = planes[slot].check(bytes, alignment(slot));
      }
      if (status != Status::ok) {
        return status;
      }
      if (!bytes) {
        continue;
      }
      for (size_t earlier = 0; earlier < slot; ++earlier) {
        if (earlier < Input && planes[earlier].region().overlaps(planes[slot].region())) {
          return Status::overlap;
        }
      }
    }
    return rotation().check(geometry.config.width);
  }

  Status active(size_t token, bool& enabled) const {
    if (token >= geometry.tokens()) {
      return Status::invalid_argument;
    }
    enabled = true;
    if (geometry.has(AIGPU_QKV_ENABLED)) {
      auto mask = planes[Enabled].as<const uint8_t>();
      if (token >= mask.size || !mask.data || mask[token] > 1) {
        return Status::malformed;
      }
      enabled = mask[token] != 0;
    }
    return Status::ok;
  }

  /// Resolve an absolute position only for an active token.
  Status position(size_t token, uint32_t& result) const {
    const auto& c = geometry.config;
    if (token >= geometry.tokens()) {
      return Status::invalid_argument;
    }
    if (!c.positions) {
      result = 0;
      return Status::ok;
    }
    uint32_t position;
    if (geometry.has(AIGPU_QKV_POSITION_IDS)) {
      auto ids = planes[Positions].as<const uint32_t>();
      if (token >= ids.size || !ids.data) {
        return Status::insufficient_storage;
      }
      position = ids[token];
    } else {
      // A disabled suffix may extend beyond the table. Only active
      // tokens reach this path. Check the offset before adding the base.
      size_t offset = token % c.tokens;
      if (offset >= c.positions) {
        return Status::invalid_argument;
      }
      position = c.first_position + offset;
    }
    if (position < c.first_position || position - c.first_position >= c.positions) {
      return Status::invalid_argument;
    }
    result = position;
    return Status::ok;
  }

  Status load(Slot slot, size_t index, double& output) const {
    if (slot >= Slots || slot == Rotary || slot < Input || slot == Positions || slot == Enabled) {
      return Status::invalid_argument;
    }
    auto data = planes[slot].as<const float>();
    if (!data.data || index >= data.size) {
      return Status::insufficient_storage;
    }
    float value = data[index];
    if (!kernels::finite(value)) {
      return Status::nonfinite;
    }
    output = value;
    return Status::ok;
  }

  Status write(Slot slot, size_t index, double value, Metrics& metrics) const {
    if (!exported(slot)) {
      return Status::invalid_argument;
    }
    auto data = planes[slot].as<float>();
    if (!data.data || index >= data.size) {
      return Status::insufficient_storage;
    }
    float result;
    Status status = narrow(value, result);
    if (status != Status::ok) {
      return status;
    }
    data[index] = result;
    ++metrics.elements;
    metrics.conversion.zeros += result == 0;
    metrics.conversion.underflow += value != 0 && result == 0;
    metrics.conversion.input_peak = kernels::maximum(metrics.conversion.input_peak, kernels::magnitude(result));
    return Status::ok;
  }
};

static_assert(sizeof(Storage) == 520);

} // namespace aigpu::dnn::qkv

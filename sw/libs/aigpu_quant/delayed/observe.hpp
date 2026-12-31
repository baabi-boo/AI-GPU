// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "history.hpp"
#include "../tensor_store.hpp"

namespace aigpu::quant::delayed {

using kernels::Buffer;
using tensor::Access;
using tensor::Metrics;
using tensor::Tensor;

template <typename T>
inline Status storage(Buffer buffer, size_t count) {
  size_t bytes;
  if (!kernels::checked_mul(count, sizeof(T), bytes)) {
    return Status::overflow;
  }
  return buffer.check(bytes, alignof(T));
}

inline constexpr size_t tile_size = 256;

inline size_t cells(const Configuration& config) {
  return size_t(config.rows) * config.cols;
}

inline size_t tiles(const Configuration& config) {
  return kernels::ceil_div(cells(config), tile_size);
}

struct alignas(8) Maximum {
  uint64_t step = 0;
  uint64_t offset = 0;
  uint32_t count = 0;
  float value = 0;

  Status check(size_t index, uint64_t expected_step, size_t length) const {
    if (index >= kernels::ceil_div(length, tile_size) || offset != index * tile_size
        || step != expected_step || count != kernels::minimum(tile_size, length - size_t(offset))) {
      return Status::wrong_order;
    }
    return kernels::finite(value) && value >= 0 ? Status::ok : Status::malformed;
  }
};

/// Flatten the logical input for deterministic tile ownership. Tensors
/// in either physical orientation are read through the same checked view.
struct alignas(8) Observe {
  Tensor input;
  Buffer maxima;
  uint64_t step = 0;

  size_t elements() const {
    return input.elements();
  }

  size_t tasks() const {
    return kernels::ceil_div(elements(), tile_size);
  }

  bool overlaps(Region other) const {
    return input.overlaps(other) || maxima.region().overlaps(other);
  }

  Status check() const {
    if (step == UINT64_MAX) {
      return Status::overflow;
    }
    Status status = input.check();
    if (status == Status::ok) {
      status = storage<Maximum>(maxima, tasks());
    }
    if (status != Status::ok) {
      return status;
    }
    return input.overlaps(maxima.region()) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval work;
    Status status = kernels::partition(tasks(), workers, worker, work);
    if (status != Status::ok || work.begin == work.end) {
      return status;
    }
    tensor::Reader reader;
    status = tensor::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    auto rows = maxima.as<Maximum>();
    for (size_t tile = work.begin; tile < work.end; ++tile) {
      size_t offset = tile * tile_size;
      size_t count = kernels::minimum(tile_size, elements() - offset);
      float peak = 0;
      for (size_t lane = 0; lane < count; ++lane) {
        size_t index = offset + lane;
        float value;
        status = reader.read(index / input.cols, index % input.cols, value);
        if (status != Status::ok) {
          return status;
        }
        peak = kernels::maximum(peak, kernels::magnitude(value));
      }
      rows[tile] = {step, offset, static_cast<uint32_t>(count), peak};
      metrics.elements += count;
    }
    return Status::ok;
  }
};

inline Status reduce(Span<const Maximum> maxima, size_t length, uint64_t step, float& result) {
  if (!length || step == UINT64_MAX) {
    return Status::invalid_argument;
  }
  size_t count = kernels::ceil_div(length, tile_size);
  Status status = maxima.check(count);
  if (status != Status::ok) {
    return status;
  }
  float peak = 0;
  for (size_t i = 0; i < count; ++i) {
    status = maxima[i].check(i, step, length);
    if (status != Status::ok) {
      return status;
    }
    peak = kernels::maximum(peak, maxima[i].value);
  }
  result = peak;
  return Status::ok;
}

/// Maxima and calibration state remain immutable throughout a call.
/// Defer the external ring mutation until all encodings succeed.
struct alignas(8) Calibrate {
  Configuration config{};
  State state{};
  Buffer maxima;
  Buffer history;
  Buffer peers;
  Buffer decision;

  size_t elements() const {
    return tiles(config);
  }

  bool overlaps(Region other) const {
    return maxima.region().overlaps(other) || history.region().overlaps(other)
        || peers.region().overlaps(other) || decision.region().overlaps(other);
  }

  Status check() const {
    Recipe recipe;
    Status status = Recipe::build(config, recipe);
    if (status == Status::ok) {
      status = check_state(recipe, state);
    }
    if (status == Status::ok) {
      status = storage<Maximum>(maxima, elements());
    }
    if (status == Status::ok) {
      status = storage<float>(history, config.history);
    }
    if (status == Status::ok) {
      status = storage<float>(peers, config.peers);
    }
    if (status == Status::ok) {
      status = storage<Decision>(decision, 1);
    }
    if (status != Status::ok) {
      return status;
    }
    if (decision.region().overlaps(maxima.region()) || decision.region().overlaps(history.region())
        || decision.region().overlaps(peers.region()) || maxima.region().overlaps(history.region())
        || maxima.region().overlaps(peers.region()) || history.region().overlaps(peers.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    if (worker >= workers) {
      return Status::invalid_argument;
    }
    if (worker) {
      return Status::ok;
    }
    Recipe recipe;
    Status status = Recipe::build(config, recipe);
    float peak;
    if (status == Status::ok) {
      status = reduce(maxima.as<const Maximum>(), cells(config), state.steps, peak);
    }
    Decision next;
    if (status == Status::ok) {
      status = History::evaluate(recipe, state, history.as<const float>(), peers.as<const float>(), peak, next);
    }
    if (status == Status::ok) {
      decision.as<Decision>()[0] = next;
      metrics.elements += elements();
    }
    return status;
  }
};

static_assert(sizeof(Maximum) == 24 && sizeof(Observe) == 88 && sizeof(Calibrate) == 128);

} // namespace aigpu::quant::delayed

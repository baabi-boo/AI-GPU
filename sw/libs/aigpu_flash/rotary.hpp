// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "geometry.hpp"

namespace aigpu::flash {

enum class Pairing : uint8_t { interleaved, split_half };
enum class Direction : uint8_t { forward, adjoint };

struct Coefficients {
  float cosine;
  float sine;

  Status check() const {
    return kernels::finite(cosine) && kernels::finite(sine) ? Status::ok : Status::nonfinite;
  }
};

/// One linear combination of a paired feature. For the transpose the
/// off-diagonal changes sign even if the table includes amplitude scaling.
struct Rotation {
  size_t other = 0;
  double diagonal = 1;
  double cross = 0;

  double transform(double current, double paired) const {
    return current * diagonal + paired * cross;
  }
};

/// Rotations can occupy a subrange, e.g. after a latent or content head.
/// Reuse a contiguous position window by shifting first_position.
struct alignas(8) Rotary {
  Buffer table;
  uint32_t first_position = 0;
  uint32_t positions = 0;
  uint32_t first_feature = 0;
  uint32_t features = 0;
  Pairing pairing = Pairing::interleaved;
  uint8_t reserved[7]{};

  bool absent() const {
    if (!table.absent() || first_position || positions || first_feature || features
        || pairing != Pairing::interleaved) {
      return false;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return false;
      }
    }
    return true;
  }

  size_t pairs() const {
    return features / 2;
  }

  Status capacity(size_t& size) const {
    if (!positions || !features || features % 2) {
      return Status::invalid_shape;
    }
    if (positions - 1 > UINT32_MAX - first_position || features > UINT32_MAX - first_feature
        || !kernels::checked_mul(positions, pairs(), size)
        || size > PTRDIFF_MAX / sizeof(Coefficients)) {
      return Status::overflow;
    }
    return Status::ok;
  }

  Status check(size_t width) const {
    if (absent()) {
      return Status::ok;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    if (pairing != Pairing::interleaved && pairing != Pairing::split_half) {
      return Status::invalid_argument;
    }
    size_t count;
    Status status = capacity(count);
    if (status != Status::ok) {
      return status;
    }
    if (first_feature > width || features > width - first_feature) {
      return Status::invalid_shape;
    }
    return records<Coefficients>(table, count);
  }

  bool covers(uint32_t position) const {
    return !features || (position >= first_position && position - first_position < positions);
  }

  bool changes(size_t feature) const {
    return feature >= first_feature && feature - first_feature < features;
  }

  /// Use after check. Unrotated features require no table access.
  Status combination(uint32_t position, size_t channel, Direction direction,
                     Rotation& output) const {
    if (!changes(channel)) {
      output = {channel, 1, 0};
      return Status::ok;
    }
    if (!covers(position)) {
      return Status::invalid_shape;
    }
    size_t local = channel - first_feature;
    size_t pair;
    size_t other;
    bool high;
    if (pairing == Pairing::split_half) {
      high = local >= pairs();
      pair = high ? local - pairs() : local;
      other = high ? channel - pairs() : channel + pairs();
    } else {
      high = local % 2;
      pair = local / 2;
      other = first_feature + (local ^ 1);
    }
    size_t index = static_cast<size_t>(position - first_position) * pairs() + pair;
    const auto& coefficient = table.as<const Coefficients>()[index];
    Status status = coefficient.check();
    if (status != Status::ok) {
      return status;
    }
    bool positive = high != (direction == Direction::adjoint);
    output = {other, coefficient.cosine, positive ? coefficient.sine : -coefficient.sine};
    return Status::ok;
  }
};

/// Build a reusable table. Frequency scaling can be global or use a
/// wavelength transition between unchanged and stretched frequencies.
struct alignas(8) Spectrum {
  Buffer inverse_frequencies;
  float theta = 10000;
  float stretch = 1;
  float amplitude = 1;
  float short_wavelength = 0;
  float long_wavelength = 0;
  uint32_t reserved = 0;

  Status check(size_t count) const {
    if (!kernels::finite(theta) || !kernels::finite(stretch) || !kernels::finite(amplitude)
        || !kernels::finite(short_wavelength) || !kernels::finite(long_wavelength)) {
      return Status::nonfinite;
    }
    if (reserved || theta <= 0 || stretch <= 0 || amplitude <= 0 || short_wavelength < 0
        || long_wavelength < 0 || (short_wavelength == 0) != (long_wavelength == 0)
        || (short_wavelength && short_wavelength >= long_wavelength)
        || (!inverse_frequencies.absent() && theta != 10000)) {
      return Status::invalid_argument;
    }
    return records<float>(inverse_frequencies, count, true);
  }

  Status frequency(size_t pair, size_t pairs, double& value) const {
    if (pair >= pairs) {
      return Status::invalid_argument;
    }
    double raw;
    if (inverse_frequencies.absent()) {
      raw = pow(static_cast<double>(theta), -static_cast<double>(pair) / pairs);
    } else {
      raw = inverse_frequencies.as<const float>()[pair];
      if (!__builtin_isfinite(raw)) {
        return Status::nonfinite;
      }
      if (raw < 0) {
        return Status::invalid_argument;
      }
    }
    double scale = 1.0 / stretch;
    if (short_wavelength && raw > 0) {
      constexpr double tau = 6.283185307179586476925286766559;
      double wavelength = tau / raw;
      if (wavelength <= short_wavelength) {
        scale = 1;
      } else if (wavelength < long_wavelength) {
        double ratio = (wavelength - short_wavelength)
                     / (static_cast<double>(long_wavelength) - short_wavelength);
        scale = (1 - ratio) + ratio * scale;
      }
    }
    value = raw * scale;
    return __builtin_isfinite(value) ? Status::ok : Status::overflow;
  }
};

struct alignas(8) BuildRotary {
  Rotary output;
  Spectrum spectrum;

  size_t tasks() const {
    return output.positions * output.pairs();
  }

  size_t elements() const {
    return 0;
  }

  bool overlaps(Region region) const {
    return output.table.region().overlaps(region)
        || spectrum.inverse_frequencies.region().overlaps(region);
  }

  Status check() const {
    if (output.absent()) {
      return Status::invalid_shape;
    }
    Status status = output.check(UINT32_MAX);
    if (status != Status::ok) {
      return status;
    }
    status = spectrum.check(output.pairs());
    if (status != Status::ok) {
      return status;
    }
    return output.table.region().overlaps(spectrum.inverse_frequencies.region())
         ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics&) const {
    Interval task;
    Status status = kernels::partition(tasks(), workers, worker, task);
    if (status != Status::ok) {
      return status;
    }
    // Assign contiguous position ranges for each frequency, so a worker
    // evaluating several positions needs only one power per frequency.
    size_t cached = SIZE_MAX;
    double frequency = 0;
    for (size_t index = task.begin; index < task.end; ++index) {
      size_t pair = index / output.positions;
      size_t position = index % output.positions;
      if (pair != cached) {
        status = spectrum.frequency(pair, output.pairs(), frequency);
        if (status != Status::ok) {
          return status;
        }
        cached = pair;
      }
      double angle = (output.first_position + position) * frequency;
      Coefficients record;
      status = narrow(cos(angle) * spectrum.amplitude, record.cosine);
      if (status != Status::ok) {
        return status;
      }
      status = narrow(sin(angle) * spectrum.amplitude, record.sine);
      if (status != Status::ok) {
        return status;
      }
      output.table.as<Coefficients>()[position * output.pairs() + pair] = record;
    }
    return Status::ok;
  }
};

/// Read an encoded head vector and apply the requested position transform
/// in FP64. The input and the table remain immutable and caller-owned.
class HeadReader {
public:
  static Status open(const Tensor& input, const Rotary& rotary, HeadReader& result) {
    Status status = rotary.check(input.cols);
    if (status != Status::ok) {
      return status;
    }
    HeadReader reader;
    status = tensor::Reader::open(input, reader.source_);
    if (status != Status::ok) {
      return status;
    }
    reader.rotary_ = rotary;
    result = reader;
    return Status::ok;
  }

  static Status open(const Tensor&&, const Rotary&, HeadReader&) = delete;

  Status read(size_t row, uint32_t position, size_t channel, double& output,
              Direction direction = Direction::forward) const {
    float raw;
    Status status = source_.read(row, channel, raw);
    if (status != Status::ok) {
      return status;
    }
    if (!rotary_.changes(channel)) {
      output = raw;
      return Status::ok;
    }
    Rotation mix;
    status = rotary_.combination(position, channel, direction, mix);
    if (status != Status::ok) {
      return status;
    }
    float other;
    status = source_.read(row, mix.other, other);
    if (status != Status::ok) {
      return status;
    }
    output = mix.transform(raw, other);
    return Status::ok;
  }

  /// Apply the transpose for a differentiating position to the rotated
  /// features at a different position. Used by both dQ and dK.
  Status pullback(size_t row, uint32_t position, uint32_t target, size_t channel,
                  double& result) const {
    double current;
    Status status = read(row, position, channel, current);
    if (status != Status::ok) {
      return status;
    }
    if (!rotary_.changes(channel)) {
      result = current;
      return Status::ok;
    }
    Rotation mix;
    status = rotary_.combination(target, channel, Direction::adjoint, mix);
    if (status != Status::ok) {
      return status;
    }
    double other;
    status = read(row, position, mix.other, other);
    if (status != Status::ok) {
      return status;
    }
    result = mix.transform(current, other);
    return Status::ok;
  }

private:
  tensor::Reader source_;
  Rotary rotary_;
};

enum class Stream : uint8_t { query, key };

struct alignas(8) Rotate {
  Batch batch;
  Rotary rotary;
  Tensor input;
  Tensor output;
  Stream stream = Stream::query;
  Direction direction = Direction::forward;
  uint8_t reserved[6]{};

  size_t elements() const {
    return output.elements();
  }

  bool overlaps(Region region) const {
    return batch.overlaps(region) || rotary.table.region().overlaps(region)
        || input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    if (rotary.absent() || (stream != Stream::query && stream != Stream::key)
        || (direction != Direction::forward && direction != Direction::adjoint)) {
      return Status::invalid_argument;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    status = rotary.check(batch.grid.width);
    if (status != Status::ok) {
      return status;
    }
    status = stream == Stream::query ? batch.grid.check_query(input) : batch.grid.check_key(input);
    if (status != Status::ok) {
      return status;
    }
    status = require_shape(output, input.rows, input.cols, Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (output.overlaps(input) || output.overlaps(batch.limits.region())
        || output.overlaps(rotary.table.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    HeadReader reader;
    Status status = HeadReader::open(input, rotary, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Destinations<1> destination{{&output}};
    return destination.assign(workers, worker, metrics, [&](size_t row, size_t col, float* cell) {
      bool query = stream == Stream::query;
      Coordinate coord = query ? batch.grid.query(row) : batch.grid.kv(row);
      Sequence sequence;
      Status result = batch.get(coord.batch, sequence);
      if (result != Status::ok) {
        return result;
      }
      if (coord.token >= (query ? sequence.queries : sequence.keys)) {
        cell[0] = 0;
        return Status::ok;
      }
      uint32_t position = query ? sequence.query_position(coord.token)
                                : sequence.key_position(coord.token);
      double value;
      result = reader.read(row, position, col, value, direction);
      return result == Status::ok ? narrow(value, cell[0]) : result;
    });
  }
};

using BuildRotaryLaunch = tensor::Launch<BuildRotary>;
using RotateLaunch = tensor::Launch<Rotate>;

static_assert(sizeof(Rotary) == 40 && sizeof(Spectrum) == 40 && sizeof(Coefficients) == 8);
static_assert(sizeof(BuildRotaryLaunch) == 120 && sizeof(RotateLaunch) == 264);

} // namespace aigpu::flash

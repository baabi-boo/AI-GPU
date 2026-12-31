// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "planes.hpp"

namespace aigpu::quant {

struct Statistics {
  size_t clipped = 0;
  size_t underflow = 0;
  size_t zeros = 0;
  size_t saturated_scales = 0;
  float input_peak = 0;
  float max_error = 0;
};

struct Quantization {
  Status status;
  Statistics statistics;
};

namespace detail {

inline Status choose_scale(Specification spec, float peak, uint8_t& raw, float& scale,
                           Statistics& stats) {
  float normalized = peak / spec.tensor_scale;
  if (!kernels::finite(normalized)) {
    return Status::overflow;
  }
  if (spec.scaling == Scaling::mx) {
    Status status = shared_exponent(spec.format, normalized, raw);
    if (status != Status::ok) {
      return status;
    }
    if (normalized > 0) {
      int exponent = binary_exponent(normalized) - binary_exponent(encoding(spec.format).max_value);
      stats.saturated_scales += exponent < -127 || exponent > 127;
    }
  } else {
    Encoding scale_code = encoding(Format::e4m3fn);
    float target = peak == 0 ? 1.0f : normalized / encoding(Format::e2m1).max_value;
    uint32_t candidate = encode_finite(target, scale_code);
    if (candidate == 0 || target > scale_code.max_value) {
      ++stats.saturated_scales;
    }
    raw = static_cast<uint8_t>(candidate == 0 ? 1 : candidate);
  }
  return effective_scale(spec, raw, scale);
}

inline Status convert(float input, float scale, Encoding code, uint32_t& raw, Statistics& stats) {
  if (!kernels::finite(input)) {
    return Status::nonfinite;
  }
  float unscaled = input / scale;
  float limit = code.integer() && input < 0 ? static_cast<float>(code.sign()) : code.max_value;
  bool clipped = kernels::magnitude(unscaled) > limit;
  raw = encode_finite(unscaled, code);
  float reconstructed = decode_finite(raw, code) * scale;
  if (!kernels::finite(reconstructed)) {
    return Status::overflow;
  }
  stats.clipped += clipped;
  stats.underflow += input != 0 && reconstructed == 0;
  stats.zeros += reconstructed == 0;
  stats.input_peak = kernels::maximum(stats.input_peak, kernels::magnitude(input));
  stats.max_error = kernels::maximum(stats.max_error, kernels::magnitude(input - reconstructed));
  return Status::ok;
}

template <typename Source>
class Encoder {
public:
  Encoder(const Source& input, Output output, Capacity required)
      : input_(input)
      , output_(output)
      , capacity_(required)
      , code_(encoding(output.shape.spec.format)) {}

  Status run(kernels::Interval lines, Statistics& stats, bool write) const {
    for (size_t line = lines.begin; line < lines.end; ++line) {
      Status status = encode_line(line, stats, write);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  float load(size_t line, size_t offset) const {
    if (output_.shape.layout == Layout::row_major) {
      return input_(line, offset);
    }
    return input_(offset, line);
  }

  Status encode_line(size_t line, Statistics& stats, bool write) const {
    const auto& spec = output_.shape.spec;
    uint8_t* bytes = output_.data.data + line * capacity_.line_bytes;
    if (write) {
      for (size_t i = 0; i < capacity_.line_bytes; ++i) {
        bytes[i] = 0;
      }
    }
    size_t width = output_.shape.width();
    size_t group = spec.scaling == Scaling::uniform ? width : spec.group_size();
    for (size_t start = 0; start < width; start += group) {
      size_t end = start + kernels::minimum(width - start, group);
      float scale = spec.tensor_scale;
      if (spec.scaling != Scaling::uniform) {
        float peak = 0.0f;
        for (size_t i = start; i < end; ++i) {
          float x = load(line, i);
          if (!kernels::finite(x)) {
            return Status::nonfinite;
          }
          peak = kernels::maximum(peak, kernels::magnitude(x));
        }
        uint8_t raw_scale;
        Status status = choose_scale(spec, peak, raw_scale, scale, stats);
        if (status != Status::ok) {
          return status;
        }
        if (write) {
          output_.scales[line * capacity_.scales_per_line + start / group] = raw_scale;
        }
      }
      for (size_t i = start; i < end; ++i) {
        uint32_t raw;
        Status status = convert(load(line, i), scale, code_, raw, stats);
        if (status != Status::ok) {
          return status;
        }
        if (write) {
          write_code(bytes, i, code_.bits, raw);
        }
      }
    }
    return Status::ok;
  }

  const Source& input_;
  Output output_;
  Capacity capacity_;
  Encoding code_;
};

template <typename Source>
inline Quantization convert_matrix(const Source& input, Output output, Capacity capacity,
                                   kernels::Interval lines) {
  if (lines.begin > lines.end || lines.end > output.shape.lines()) {
    return {Status::invalid_argument, {}};
  }
  Encoder<Source> encoder(input, output, capacity);
  Statistics stats;
  Status status = encoder.run(lines, stats, false);
  if (status != Status::ok) {
    return {status, {}};
  }
  Statistics scratch;
  status = encoder.run(lines, scratch, true);
  return {status, stats};
}

} // namespace detail

/// Commit only these physical lines. Separate workers must own disjoint ranges.
inline Quantization quantize_lines(Matrix<const float> source, Output output,
                                   kernels::Interval lines) {
  Status status = source.check();
  if (status != Status::ok) {
    return {status, {}};
  }
  if (source.rows != output.shape.rows || source.cols != output.shape.cols) {
    return {Status::invalid_shape, {}};
  }
  Capacity capacity;
  status = output.check_storage(capacity);
  if (status != Status::ok) {
    return {status, {}};
  }
  if (output.overlaps(source.region(), capacity)) {
    return {Status::overlap, {}};
  }
  return detail::convert_matrix(source, output, capacity, lines);
}

/// Validate every conversion before writing either plane.
inline Quantization quantize(Matrix<const float> source, Output output) {
  return quantize_lines(source, output, {0, output.shape.lines()});
}

/// Change format and blocking in one traversal without a full-size float buffer.
inline Quantization requantize(const Reader& input, Output output) {
  if (input.shape().rows != output.shape.rows || input.shape().cols != output.shape.cols) {
    return {Status::invalid_shape, {}};
  }
  Capacity capacity;
  Status status = output.check_storage(capacity);
  if (status != Status::ok) {
    return {status, {}};
  }
  if (input.overlaps(output.data.region(capacity.data_bytes))
      || input.overlaps(output.scales.region(capacity.scale_bytes))) {
    return {Status::overlap, {}};
  }
  return detail::convert_matrix(input, output, capacity, {0, output.shape.lines()});
}

struct ScalePolicy {
  Format format = Format::e4m3fn;
  size_t interval = 1;
  unsigned margin = 0;
  bool power_of_two = true;
};

/// The current sample is recorded after conversion. Failed conversions never age history.
class DelayedScale {
public:
  DelayedScale() = default;
  DelayedScale(const DelayedScale&) = delete;
  DelayedScale& operator=(const DelayedScale&) = delete;

  static Status create(Span<float> peak_history, ScalePolicy policy, float initial_scale,
                       DelayedScale& result) {
    if (peak_history.empty() || policy.interval == 0 || policy.margin > 30
        || !kernels::finite(initial_scale) || initial_scale <= 0) {
      return Status::invalid_argument;
    }
    if (policy.format != Format::e4m3fn && policy.format != Format::e5m2) {
      return Status::unsupported;
    }
    Status status = peak_history.check(peak_history.size);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = 0; i < peak_history.size; ++i) {
      peak_history[i] = 0;
    }
    result.history_ = peak_history;
    result.policy_ = policy;
    result.scale_ = initial_scale;
    result.cursor_ = 0;
    result.age_ = 0;
    return Status::ok;
  }

  float scale() const {
    return scale_;
  }

  /// Record one global maximum, e.g. after a parallel reduction.
  Status observe(float peak) {
    if (history_.empty() || peak < 0 || !kernels::finite(peak)) {
      return Status::invalid_argument;
    }
    history_[cursor_] = peak;
    cursor_ = (cursor_ + 1) % history_.size;
    if (++age_ != policy_.interval) {
      return Status::ok;
    }
    age_ = 0;
    float largest = 0;
    for (size_t i = 0; i < history_.size; ++i) {
      largest = kernels::maximum(largest, history_[i]);
    }
    if (largest != 0) {
      float divisor = encoding(policy_.format).max_value;
      float margin = static_cast<float>(1u << policy_.margin);
      float target = largest / (divisor / margin);
      if (!kernels::finite(target)) {
        scale_ = from_bits(0x7f000000);
      } else if (target < from_bits(0x00800000)) {
        scale_ = from_bits(0x00800000);
      } else if (policy_.power_of_two) {
        uint32_t bits = bits_of(target);
        uint32_t power = (bits >> 23) + ((bits & 0x7fffff) != 0);
        scale_ = from_bits(kernels::minimum(254u, power) << 23);
      } else {
        scale_ = target;
      }
    }
    return Status::ok;
  }

  Quantization apply(Matrix<const float> source, Layout layout, Span<uint8_t> destination,
                     Input& encoded) {
    if (history_.empty()) {
      return {Status::invalid_argument, {}};
    }
    Shape shape{source.rows, source.cols, layout, {policy_.format, Scaling::uniform, scale_}};
    Output output{shape, destination, {}};
    Capacity capacity;
    Status status = output.check_storage(capacity);
    if (status != Status::ok) {
      return {status, {}};
    }
    status = source.check();
    if (status != Status::ok) {
      return {status, {}};
    }
    Region history = history_.region(history_.size);
    if (source.region().overlaps(history) || output.overlaps(history, capacity)) {
      return {Status::overlap, {}};
    }
    Quantization result = quantize(source, output);
    if (result.status == Status::ok) {
      encoded = output.read_only();
      result.status = observe(result.statistics.input_peak);
    }
    return result;
  }

private:
  Span<float> history_{};
  ScalePolicy policy_{};
  size_t cursor_ = 0;
  size_t age_ = 0;
  float scale_ = 1.0f;
};

} // namespace aigpu::quant

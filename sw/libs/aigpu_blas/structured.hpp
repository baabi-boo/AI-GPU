// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../aigpu_quant/tensor_store.hpp"

namespace aigpu::blas::linear {

using kernels::Buffer;
using kernels::Layout;
using kernels::Region;
using kernels::Span;
using kernels::Status;
using tensor::Access;
using tensor::Chunk;
using tensor::Metrics;
using tensor::Tensor;

/// One pair of stored lanes per logical quartet, with a four-bit membership mask.
/// A zero logical_width means the tensor is dense. In the compressed case
/// block scaling is applied to the two retained lanes, after selection.
struct alignas(8) Operand {
  Tensor values;
  Buffer selectors;
  uint64_t selector_pitch = 0;
  uint32_t logical_width = 0;
  uint32_t reserved = 0;

  bool absent() const {
    return values.absent() && selectors.absent() && !selector_pitch && !logical_width && !reserved;
  }

  bool sparse() const {
    return logical_width != 0;
  }

  size_t width() const {
    return sparse() ? logical_width : values.width();
  }

  size_t rows() const {
    return values.layout == Layout::row_major ? values.rows : width();
  }

  size_t cols() const {
    return values.layout == Layout::row_major ? width() : values.cols;
  }

  size_t groups() const {
    return kernels::ceil_div(width(), 4);
  }

  size_t mask_bytes() const {
    return kernels::ceil_div(groups(), 2);
  }

  Operand transpose() const {
    Operand result = *this;
    result.values = values.transpose();
    return result;
  }

  bool overlaps(Region region) const {
    return values.overlaps(region) || selectors.region().overlaps(region);
  }

  bool overlaps(const Tensor& output) const {
    return values.overlaps(output) || output.overlaps(selectors.region());
  }

  Status check(Access access = Access::input) const {
    Status status = values.check(access);
    if (status != Status::ok) {
      return status;
    }
    if (reserved != 0) {
      return Status::invalid_argument;
    }
    if (!sparse()) {
      return selectors.absent() && !selector_pitch ? Status::ok : Status::invalid_argument;
    }
    if (selector_pitch > SIZE_MAX) {
      return Status::overflow;
    }
    if (values.width() != groups() * 2) {
      return Status::invalid_shape;
    }
    size_t bytes;
    status = tensor::extent(values.lines(), selector_pitch, mask_bytes(), bytes);
    if (status != Status::ok) {
      return status;
    }
    status = selectors.check(bytes);
    if (status != Status::ok) {
      return status;
    }
    return values.overlaps(selectors.region()) ? Status::overlap : Status::ok;
  }

  /// Make a logical tile that includes a contiguous interval of full physical lines.
  Status lines_view(size_t first, size_t count, Operand& result) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    Operand part = *this;
    status = values.lines_view(first, count, part.values);
    if (status != Status::ok) {
      return status;
    }
    if (sparse()) {
      size_t bytes = (count - 1) * selector_pitch + mask_bytes();
      status = selectors.subrange(first * selector_pitch, bytes, part.selectors);
      if (status != Status::ok) {
        return status;
      }
    }
    result = part;
    return Status::ok;
  }

  static Operand dense(Tensor view) {
    return {view, {}, 0, 0, 0};
  }
};

/// The two retained lanes are stored in increasing K order, including
/// explicit zeros when a quartet has fewer than two nonzero values.
struct Quartet {
  float values[4]{};

  uint8_t choose() const {
    unsigned first = 0;
    unsigned second = 1;
    if (kernels::magnitude(values[second]) > kernels::magnitude(values[first])) {
      first = 1;
      second = 0;
    }
    for (unsigned i = 2; i < 4; ++i) {
      float current = kernels::magnitude(values[i]);
      if (current > kernels::magnitude(values[first])) {
        second = first;
        first = i;
      } else if (current > kernels::magnitude(values[second])) {
        second = i;
      }
    }
    return static_cast<uint8_t>((1u << first) | (1u << second));
  }
};

class OperandReader {
public:
  static Status open(const Operand& operand, OperandReader& result) {
    Status status = operand.check();
    if (status != Status::ok) {
      return status;
    }
    OperandReader reader;
    reader.operand_ = &operand;
    status = tensor::Reader::open(operand.values, reader.values_);
    if (status == Status::ok) {
      result = reader;
    }
    return status;
  }

  static Status open(const Operand&&, OperandReader&) = delete;

  /// Read a quartet of logical values in physical line order.
  Status quartet(size_t line, size_t group, Quartet& output) const {
    if (!operand_ || line >= operand_->values.lines() || group >= operand_->groups()) {
      return Status::invalid_argument;
    }
    Quartet decoded;
    if (!operand_->sparse()) {
      for (size_t i = 0; i < 4 && group * 4 + i < operand_->width(); ++i) {
        Status status = values_.physical(line, group * 4 + i, decoded.values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    } else {
      uint8_t mask;
      Status status = selector(line, group, mask);
      if (status != Status::ok) {
        return status;
      }
      size_t offset = group * 2;
      for (size_t i = 0; i < 4; ++i) {
        if ((mask & (1u << i)) == 0) {
          continue;
        }
        float value;
        status = values_.physical(line, offset++, value);
        if (status != Status::ok) {
          return status;
        }
        if (group * 4 + i >= operand_->width() && value != 0) {
          return Status::malformed;
        }
        decoded.values[i] = value;
      }
    }
    output = decoded;
    return Status::ok;
  }

  Status read(size_t row, size_t col, float& value) const {
    if (!operand_ || row >= operand_->rows() || col >= operand_->cols()) {
      return Status::invalid_argument;
    }
    if (!operand_->sparse()) {
      return values_.read(row, col, value);
    }
    bool by_row = operand_->values.layout == Layout::row_major;
    size_t line = by_row ? row : col;
    size_t lane = by_row ? col : row;
    Quartet decoded;
    Status status = quartet(line, lane / 4, decoded);
    if (status == Status::ok) {
      value = decoded.values[lane % 4];
    }
    return status;
  }

  Status validate() const {
    if (!operand_) {
      return Status::invalid_argument;
    }
    if (!operand_->sparse()) {
      return values_.validate();
    }
    for (size_t line = 0; line < operand_->values.lines(); ++line) {
      for (size_t group = 0; group < operand_->groups(); ++group) {
        Quartet decoded;
        Status status = quartet(line, group, decoded);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

private:
  Status selector(size_t line, size_t group, uint8_t& mask) const {
    size_t offset = line * operand_->selector_pitch + group / 2;
    uint8_t packed = operand_->selectors.as<const uint8_t>()[offset];
    if (group % 2 == 0 && group + 1 == operand_->groups() && (packed & 0xf0u) != 0) {
      return Status::malformed;
    }
    uint8_t selected = static_cast<uint8_t>((packed >> (4 * (group % 2))) & 15);
    if (__builtin_popcount(selected) != 2) {
      return Status::malformed;
    }
    mask = selected;
    return Status::ok;
  }

  const Operand* operand_ = nullptr;
  tensor::Reader values_;
};

enum class Selection : uint8_t { exact, largest };

struct alignas(8) Discarded {
  uint64_t removed = 0;
  uint64_t retained = 0;
  double squared = 0;
  float maximum = 0;
  uint32_t reserved = 0;

  Status check(size_t lanes) const {
    if (removed > lanes || retained > lanes - removed || reserved
        || !__builtin_isfinite(squared) || !kernels::finite(maximum)
        || squared < 0 || maximum < 0 || (!removed && (maximum != 0 || squared != 0))) {
      return Status::malformed;
    }
    return Status::ok;
  }

  void discard(float value) {
    ++removed;
    squared += static_cast<double>(value) * value;
    maximum = kernels::maximum(maximum, kernels::magnitude(value));
  }
};

/// Narrow the requested dimension to two values per quartet. The input
/// orientation can differ from the output orientation. Optional loss records
/// are per physical output line and measure selection before requantization.
struct alignas(8) Compress {
  Tensor input;
  Operand output;
  Buffer loss;
  Selection policy = Selection::exact;
  uint8_t reserved[7]{};

  size_t elements() const {
    return output.values.lines() * output.values.width();
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region) || loss.region().overlaps(region);
  }

  Status check() const {
    if (policy != Selection::exact && policy != Selection::largest) {
      return Status::unsupported;
    }
    for (uint8_t byte : reserved) {
      if (byte) {
        return Status::invalid_argument;
      }
    }
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check(Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (!output.sparse() || input.rows != output.rows() || input.cols != output.cols()) {
      return Status::invalid_shape;
    }
    if (!loss.absent()) {
      size_t bytes;
      if (!kernels::checked_mul(output.values.lines(), sizeof(Discarded), bytes)) {
        return Status::overflow;
      }
      status = loss.check(bytes, alignof(Discarded));
      if (status != Status::ok) {
        return status;
      }
    }
    if (output.overlaps(input) || output.overlaps(loss.region()) || input.overlaps(loss.region())) {
      return Status::overlap;
    }
    return Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval part;
    Status status = kernels::partition(output.values.lines(), workers, worker, part);
    if (status != Status::ok || part.begin == part.end) {
      return status;
    }
    tensor::Reader source;
    tensor::Writer writer;
    status = tensor::Reader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Writer::open(output.values, writer);
    if (status != Status::ok) {
      return status;
    }
    for (size_t line = part.begin; line < part.end; ++line) {
      Discarded record;
      status = compress_line(source, writer, line, metrics, record);
      if (status != Status::ok) {
        return status;
      }
      if (!loss.absent()) {
        loss.as<Discarded>()[line] = record;
      }
    }
    return Status::ok;
  }

  Status summarize(Span<const Discarded> records, Discarded& result) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    if (loss.absent()) {
      return Status::invalid_argument;
    }
    status = records.check(output.values.lines());
    if (status != Status::ok) {
      return status;
    }
    Discarded total;
    for (size_t line = 0; line < output.values.lines(); ++line) {
      const auto& item = records[line];
      status = item.check(output.width());
      if (status != Status::ok || (policy == Selection::exact && item.removed != 0)
          || item.retained > output.values.width()) {
        return Status::malformed;
      }
      total.removed += item.removed;
      total.retained += item.retained;
      total.squared += item.squared;
      total.maximum = kernels::maximum(total.maximum, item.maximum);
    }
    if (!__builtin_isfinite(total.squared)) {
      return Status::overflow;
    }
    result = total;
    return Status::ok;
  }

private:
  Status gather(const tensor::Reader& source, size_t line, size_t group, Quartet& values) const {
    for (size_t i = 0; i < 4; ++i) {
      size_t offset = group * 4 + i;
      if (offset < output.width()) {
        size_t row;
        size_t col;
        output.values.coordinate(line, offset, row, col);
        Status status = source.read(row, col, values.values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    return Status::ok;
  }

  Status compress_line(const tensor::Reader& source, const tensor::Writer& writer, size_t line,
                       Metrics& metrics, Discarded& record) const {
    for (size_t begin = 0; begin < output.values.width(); begin += tensor::chunk_width) {
      size_t count = kernels::minimum(output.values.width() - begin, tensor::chunk_width);
      float values[tensor::chunk_width];
      uint8_t masks[tensor::chunk_width / 4]{};
      size_t written = 0;
      for (size_t group = 0; group < count / 2; ++group) {
        Quartet block;
        Status status = gather(source, line, begin / 2 + group, block);
        if (status != Status::ok) {
          return status;
        }
        uint8_t chosen = block.choose();
        masks[group / 2] |= static_cast<uint8_t>(chosen << (4 * (group % 2)));
        for (size_t lane = 0; lane < 4; ++lane) {
          float value = block.values[lane];
          if (chosen & (1u << lane)) {
            values[written++] = value;
            record.retained += value != 0;
          } else if (value != 0) {
            if (policy == Selection::exact) {
              return Status::rejected;
            }
            record.discard(value);
          }
        }
      }
      Status status = writer.store({line, begin, count}, {values, written}, metrics);
      if (status != Status::ok) {
        return status;
      }
      size_t first = line * output.selector_pitch + begin / 4;
      for (size_t i = 0; i < kernels::ceil_div(count, 4); ++i) {
        output.selectors.as<uint8_t>()[first + i] = masks[i];
      }
    }
    return Status::ok;
  }
};

struct alignas(8) Expand {
  Operand input;
  Tensor output;

  size_t elements() const {
    return static_cast<size_t>(output.rows) * output.cols;
  }

  bool overlaps(Region region) const {
    return input.overlaps(region) || output.overlaps(region);
  }

  Status check() const {
    Status status = input.check();
    if (status != Status::ok) {
      return status;
    }
    status = output.check(Access::writable);
    if (status != Status::ok) {
      return status;
    }
    if (!input.sparse() || input.rows() != output.rows || input.cols() != output.cols) {
      return Status::invalid_shape;
    }
    return input.overlaps(output) ? Status::overlap : Status::ok;
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    kernels::Interval range;
    Status status = kernels::partition(output.chunks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    OperandReader source;
    tensor::Writer target;
    status = OperandReader::open(input, source);
    if (status != Status::ok) {
      return status;
    }
    status = tensor::Writer::open(output, target);
    if (status != Status::ok) {
      return status;
    }
    for (size_t index = range.begin; index < range.end; ++index) {
      Chunk chunk;
      status = output.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      float values[tensor::chunk_width];
      for (size_t i = 0; i < chunk.count; ++i) {
        size_t row;
        size_t col;
        output.coordinate(chunk.line, chunk.start + i, row, col);
        status = source.read(row, col, values[i]);
        if (status != Status::ok) {
          return status;
        }
      }
      status = target.store(chunk, {values, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using Compression = tensor::Launch<Compress>;
using Expansion = tensor::Launch<Expand>;

static_assert(sizeof(Operand) == 96 && sizeof(Discarded) == 32);
static_assert(sizeof(Compression) == 224 && sizeof(Expansion) == 200);

} // namespace aigpu::blas::linear

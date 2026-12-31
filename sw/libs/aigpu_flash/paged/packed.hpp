// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "read.hpp"

namespace aigpu::flash::paged {

/// Prefixes are uint32 token offsets of length batches+1. Consecutive
/// equal values represent an empty slot. Query and KV rows may have
/// unrelated totals during decode or cross attention.
enum class Times : uint8_t { queries, keys };

struct alignas(8) Prefix {
  Batch batch;
  Buffer starts;
  uint32_t total = 0;
  Times times = Times::queries;
  uint8_t reserved[3]{};

  Status check() const {
    if (reserved[0] || reserved[1] || reserved[2]) {
      return Status::invalid_argument;
    }
    if (times != Times::queries && times != Times::keys) {
      return Status::unsupported;
    }
    Status status = batch.check();
    if (status != Status::ok) {
      return status;
    }
    size_t batches = batch.grid.batches;
    if (batches == SIZE_MAX || total > batches * slots()) {
      return Status::overflow;
    }
    if (starts.region().overlaps(batch.limits.region())) {
      return Status::overlap;
    }
    return records<uint32_t>(starts, batches + 1);
  }

  size_t slots() const {
    return times == Times::queries ? batch.grid.queries : batch.grid.keys;
  }

  bool overlaps(Region region) const {
    return starts.region().overlaps(region) || batch.overlaps(region);
  }

  /// Validate one prefix interval against its authoritative sequence
  /// record before interpreting the offsets as addresses.
  Status interval(size_t slot, Interval& result) const {
    Sequence sequence;
    Status status = batch.get(slot, sequence);
    if (status != Status::ok) {
      return status;
    }
    size_t count = times == Times::queries ? sequence.queries : sequence.keys;
    auto offsets = starts.as<const uint32_t>();
    size_t first = offsets[slot];
    size_t last = offsets[slot + 1];
    if (first > last || last > total || last - first != count
        || (!slot && first) || (slot + 1 == batch.grid.batches && last != total)) {
      return Status::malformed;
    }
    result = {first, last};
    return Status::ok;
  }

  Status validate(size_t workers = 1, size_t worker = 0) const {
    Status status = check();
    if (status != Status::ok) {
      return status;
    }
    Interval range;
    status = kernels::partition(batch.grid.batches, workers, worker, range);
    if (status != Status::ok) {
      return status;
    }
    for (size_t i = range.begin; i < range.end; ++i) {
      Interval part;
      status = interval(i, part);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

  /// Find the first interval ending strictly after a packed token. This
  /// selects the nonempty interval even when a run of empty slots shares
  /// its start offset.
  Status locate(size_t packed, size_t& slot, size_t& token) const {
    if (packed >= total) {
      return Status::invalid_argument;
    }
    auto offsets = starts.as<const uint32_t>();
    size_t low = 0;
    size_t high = batch.grid.batches;
    while (low < high) {
      size_t mid = low + (high - low) / 2;
      if (offsets[mid + 1] <= packed) {
        low = mid + 1;
      } else {
        high = mid;
      }
    }
    Interval region;
    Status status = interval(low, region);
    if (status != Status::ok) {
      return status;
    }
    if (packed < region.begin || packed >= region.end) {
      return Status::malformed;
    }
    slot = low;
    token = packed - region.begin;
    return Status::ok;
  }
};

enum class Feature : uint8_t { query, key, value, output };

/// Matrix is an ordinary projection result [packed token, head * width].
/// Compact flattens the heads into distinct rows in packed token order.
/// Padded has one head vector per row in the grid's configured order.
enum class Form : uint8_t { matrix, compact, padded };

struct Vectors {
  uint32_t heads = 0;
  uint32_t width = 0;

  static Status select(const Geometry& grid, Feature feature, Vectors& output) {
    switch (feature) {
    case Feature::query:
      output = {grid.heads, grid.width};
      return Status::ok;
    case Feature::key:
      output = {grid.kv_heads, grid.width};
      return Status::ok;
    case Feature::value:
      output = {grid.kv_heads, grid.values};
      return Status::ok;
    case Feature::output:
      output = {grid.heads, grid.values};
      return Status::ok;
    default:
      return Status::unsupported;
    }
  }

  Status extent(const Prefix& prefix, Form form, size_t& rows, size_t& columns) const {
    size_t tokens = prefix.total;
    if (!tokens || !heads || !width) {
      return Status::invalid_shape;
    }
    if (form == Form::matrix) {
      if (width > UINT32_MAX / heads) {
        return Status::overflow;
      }
      rows = tokens;
      columns = static_cast<size_t>(heads) * width;
      return Status::ok;
    }
    if (form == Form::padded) {
      tokens = prefix.slots() * prefix.batch.grid.batches;
    } else if (form != Form::compact) {
      return Status::unsupported;
    }
    if (tokens > UINT32_MAX / heads) {
      return Status::overflow;
    }
    rows = tokens * heads;
    columns = width;
    return Status::ok;
  }
};

/// Fused matrix inputs may contain several projections. The first column
/// identifies a contiguous channel range without rebinding or re-encoding
/// an unaligned slice of a packed input tensor.
struct alignas(8) Repack {
  Prefix prefix;
  Tensor input;
  Tensor output;
  uint32_t first = 0;
  Feature feature = Feature::query;
  Form source = Form::matrix;
  Form destination = Form::padded;
  uint8_t reserved = 0;

  Status check() const {
    if (reserved || (first && source != Form::matrix)) {
      return Status::invalid_argument;
    }
    Status status = prefix.check();
    if (status != Status::ok) {
      return status;
    }
    Vectors vectors;
    status = Vectors::select(prefix.batch.grid, feature, vectors);
    if (status != Status::ok) {
      return status;
    }
    size_t rows;
    size_t columns;
    status = vectors.extent(prefix, source, rows, columns);
    if (status != Status::ok) {
      return status;
    }
    status = input.check();
    if (status != Status::ok) {
      return status;
    }
    if (input.rows != rows || input.cols < columns || first > input.cols - columns
        || (source != Form::matrix && input.cols != columns)) {
      return Status::invalid_shape;
    }
    status = vectors.extent(prefix, destination, rows, columns);
    if (status != Status::ok) {
      return status;
    }
    status = row_output(output, rows, columns);
    if (status != Status::ok) {
      return status;
    }
    return input.overlaps(output) || intersects(prefix, output) ? Status::overlap : Status::ok;
  }

  bool overlaps(Region region) const {
    return prefix.overlaps(region) || input.overlaps(region) || output.overlaps(region);
  }

  size_t tasks() const {
    return output.chunks();
  }

  size_t elements() const {
    return output.elements();
  }

  Status run(size_t workers, size_t worker, Metrics& metrics) const {
    Status status = prefix.validate(workers, worker);
    if (status != Status::ok) {
      return status;
    }
    Interval range;
    status = kernels::partition(tasks(), workers, worker, range);
    if (status != Status::ok || range.begin == range.end) {
      return status;
    }
    Vectors vectors;
    status = Vectors::select(prefix.batch.grid, feature, vectors);
    if (status != Status::ok) {
      return status;
    }
    tensor::Reader reader;
    status = tensor::Reader::open(input, reader);
    if (status != Status::ok) {
      return status;
    }
    tensor::Writer writer;
    status = tensor::Writer::open(output, writer);
    if (status != Status::ok) {
      return status;
    }
    Token token;
    size_t line = SIZE_MAX;
    for (size_t index = range.begin; index < range.end; ++index) {
      Chunk chunk;
      status = output.chunk(index, chunk);
      if (status != Status::ok) {
        return status;
      }
      if (line != chunk.line) {
        status = decode_line(vectors, chunk.line, token);
        if (status != Status::ok) {
          return status;
        }
        line = chunk.line;
      }
      float values[tensor::chunk_width]{};
      if (token.active) {
        status = read(vectors, token, chunk, reader, values);
        if (status != Status::ok) {
          return status;
        }
      }
      status = writer.store(chunk, {values, chunk.count}, metrics);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }

private:
  struct Token {
    size_t packed = 0;
    size_t slot = 0;
    size_t time = 0;
    size_t head = 0;
    bool active = true;
  };

  Status decode_line(Vectors vectors, size_t line, Token& result) const {
    Token token;
    if (destination == Form::padded) {
      size_t slots = prefix.slots();
      token.slot = line / vectors.heads / slots;
      if (prefix.batch.grid.order == Order::token_major) {
        token.time = line / vectors.heads % slots;
        token.head = line % vectors.heads;
      } else {
        token.time = line % slots;
        token.head = line / slots % vectors.heads;
      }
      Interval interval;
      Status status = prefix.interval(token.slot, interval);
      if (status != Status::ok) {
        return status;
      }
      token.active = token.time < interval.end - interval.begin;
      if (token.active) {
        token.packed = interval.begin + token.time;
      }
    } else {
      token.packed = destination == Form::compact ? line / vectors.heads : line;
      token.head = destination == Form::compact ? line % vectors.heads : 0;
      if (source == Form::padded) {
        Status status = prefix.locate(token.packed, token.slot, token.time);
        if (status != Status::ok) {
          return status;
        }
      }
    }
    result = token;
    return Status::ok;
  }

  Status read(Vectors vectors, const Token& token, Chunk chunk, const tensor::Reader& reader,
              float* values) const {
    for (size_t i = 0; i < chunk.count; ++i) {
      size_t head = token.head;
      size_t column = chunk.start + i;
      if (destination == Form::matrix) {
        head = column / vectors.width;
        column %= vectors.width;
      }
      size_t row;
      if (source == Form::matrix) {
        row = token.packed;
        column += first + head * vectors.width;
      } else if (source == Form::compact) {
        row = token.packed * vectors.heads + head;
      } else if (prefix.batch.grid.order == Order::token_major) {
        row = (token.slot * prefix.slots() + token.time) * vectors.heads + head;
      } else {
        row = (token.slot * vectors.heads + head) * prefix.slots() + token.time;
      }
      Status status = reader.read(row, column, values[i]);
      if (status != Status::ok) {
        return status;
      }
    }
    return Status::ok;
  }
};

using RepackLaunch = tensor::Launch<Repack>;

static_assert(sizeof(Prefix) == 72 && sizeof(RepackLaunch) == 248);

} // namespace aigpu::flash::paged
